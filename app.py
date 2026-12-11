
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from pathlib import Path
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw
import sqlite3, hashlib, secrets, os, io, json, hmac, base64, qrcode, csv
from qrcode.constants import ERROR_CORRECT_H
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from cryptography.fernet import Fernet, InvalidToken

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
# Railway mounts a persistent volume at /data. Locally, keep data beside the app.
DATA_DIR = Path(os.environ.get("DABAN_DATA_DIR", str(BASE))).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS = DATA_DIR / "uploads"
DB = DATA_DIR / "daban_police.db"
LOGO = BASE / "daban_police_emblem.png"
UPLOADS.mkdir(parents=True, exist_ok=True)
SECRET_FILE = DATA_DIR / ".daban_secret"
def load_secret():
    configured = os.environ.get("DABAN_SECRET")
    if configured:
        if len(configured) < 32:
            raise RuntimeError("DABAN_SECRET must contain at least 32 characters.")
        return configured
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text(encoding="utf-8").strip()
    generated = secrets.token_urlsafe(48)
    SECRET_FILE.write_text(generated, encoding="utf-8")
    try:
        SECRET_FILE.chmod(0o600)
    except OSError:
        pass
    return generated
SECRET = load_secret()
PRODUCTION = os.environ.get("DABAN_PRODUCTION", "0") == "1"
HTTPS_ONLY = os.environ.get("DABAN_HTTPS_ONLY", "0") == "1"
if PRODUCTION:
    admin_password = os.environ.get("DABAN_ADMIN_PASSWORD", "")
    admin_username = os.environ.get("DABAN_ADMIN_USERNAME", "")
    if len(admin_username) < 4 or len(admin_password) < 14:
        raise RuntimeError("For online deployment, set DABAN_ADMIN_USERNAME (4+ chars) and DABAN_ADMIN_PASSWORD (14+ chars).")
app = FastAPI(title="DABAN POLICE AI", version="1.1.0")
app.add_middleware(SessionMiddleware, secret_key=SECRET, same_site="lax", https_only=HTTPS_ONLY, max_age=8*60*60)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

@app.get("/health")
def health():
    return {"status": "ok", "service": "DABAN POLICE AI"}

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def pw_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
    return salt.hex() + "$" + digest.hex()

def pw_check(password, stored):
    try:
        salt, digest = stored.split("$")
        return hmac.compare_digest(pw_hash(password, bytes.fromhex(salt)).split("$")[1], digest)
    except Exception:
        return False

def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
      role TEXT NOT NULL CHECK(role IN ('admin','officer')), full_name TEXT NOT NULL, active INTEGER DEFAULT 1, permissions TEXT DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS vehicles(
      id INTEGER PRIMARY KEY, record_id TEXT UNIQUE NOT NULL, qr_token TEXT UNIQUE NOT NULL,
      plate TEXT NOT NULL, make TEXT, model TEXT, year TEXT, color TEXT, category TEXT, vin TEXT,
      owner_name TEXT, owner_phone TEXT, owner_note TEXT, status TEXT DEFAULT 'Active',
      front_photo TEXT, rear_photo TEXT, left_photo TEXT, right_photo TEXT,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS vehicle_documents(
      id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL, document_type TEXT NOT NULL,
      original_name TEXT NOT NULL, encrypted_path TEXT NOT NULL, content_type TEXT NOT NULL,
      uploaded_by INTEGER, created_at TEXT NOT NULL,
      FOREIGN KEY(vehicle_id) REFERENCES vehicles(id), FOREIGN KEY(uploaded_by) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS inspections(
      id INTEGER PRIMARY KEY, vehicle_id INTEGER, officer_id INTEGER, result TEXT NOT NULL,
      plate_observed TEXT, notes TEXT, checkpoint TEXT, latitude REAL, longitude REAL,
      created_at TEXT NOT NULL,
      FOREIGN KEY(vehicle_id) REFERENCES vehicles(id), FOREIGN KEY(officer_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS audit(
      id INTEGER PRIMARY KEY, user_id INTEGER, action TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL
    );
    """)
    admin_username = os.environ.get("DABAN_ADMIN_USERNAME", "admin")
    admin_password = os.environ.get("DABAN_ADMIN_PASSWORD", "DabanDemo2026!")
    if not con.execute("SELECT 1 FROM users WHERE username=?", (admin_username,)).fetchone():
        con.execute("INSERT INTO users(username,password_hash,role,full_name) VALUES(?,?,?,?)",
                    (admin_username, pw_hash(admin_password), "admin", "System Administrator"))
    # Demo officer is created only outside production unless explicitly configured.
    officer_username = os.environ.get("DABAN_OFFICER_USERNAME", "" if PRODUCTION else "officer")
    officer_password = os.environ.get("DABAN_OFFICER_PASSWORD", "" if PRODUCTION else "OfficerDemo2026!")
    if officer_username and officer_password and not con.execute("SELECT 1 FROM users WHERE username=?", (officer_username,)).fetchone():
        con.execute("INSERT INTO users(username,password_hash,role,full_name) VALUES(?,?,?,?)",
                    (officer_username, pw_hash(officer_password), "officer", "Police Officer"))
    if con.execute("SELECT COUNT(*) n FROM vehicles").fetchone()["n"] == 0:
        now = datetime.now(timezone.utc).isoformat()
        samples = [
          ("DBN-0001","Toyota","Corolla","2022","White","Private","Demo Owner One"),
          ("DBN-0002","Kia","Sportage","2021","Black","SUV","Demo Owner Two"),
          ("DBN-0003","Hyundai","Elantra","2023","Silver","Private","Demo Owner Three")
        ]
        for i,(plate,make,model,year,color,cat,owner) in enumerate(samples,1):
            token = secrets.token_urlsafe(24)
            con.execute("""INSERT INTO vehicles(record_id,qr_token,plate,make,model,year,color,category,owner_name,status,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (f"DBN-DEMO-{i:04d}",token,plate,make,model,year,color,cat,owner,"Active",now,now))
    # Per-officer permission profile. Admin permissions are always unrestricted.
    user_cols = {r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()}
    if "permissions" not in user_cols:
        con.execute("ALTER TABLE users ADD COLUMN permissions TEXT DEFAULT '{}' ")
    default_perms = {"scan": True, "view_vehicle_basic": True, "view_owner": False,
                     "view_photos": False, "view_documents": False, "inspect": True,
                     "view_own_history": True, "view_all_history": False}
    con.execute("UPDATE users SET permissions=? WHERE role='officer' AND (permissions IS NULL OR permissions='{}')", (json.dumps(default_perms),))
    # Backward-compatible additions for databases created by earlier project versions.
    existing = {r["name"] for r in con.execute("PRAGMA table_info(vehicles)").fetchall()}
    for col, definition in [
      ("national_id","TEXT"),("passport_number","TEXT"),("license_number","TEXT"),
      ("school_certificate_info","TEXT")
    ]:
        if col not in existing:
            con.execute(f"ALTER TABLE vehicles ADD COLUMN {col} {definition}")
    # Migrate prior prototype photo URLs to authenticated photo delivery.
    for photo_col in ("front_photo","rear_photo","left_photo","right_photo"):
        con.execute(f"UPDATE vehicles SET {photo_col}=REPLACE({photo_col}, '/uploads/', '/api/photos/') WHERE {photo_col} LIKE '/uploads/%'")
    con.commit(); con.close()

init_db()

def document_cipher():
    # Derive a Fernet key from the server secret. Set DABAN_SECRET to a long random value.
    raw = hashlib.pbkdf2_hmac("sha256", SECRET.encode(), b"DABAN-POLICE-DOCS-v1", 390000, dklen=32)
    return Fernet(base64.urlsafe_b64encode(raw))

def save_encrypted_document(vehicle_id, doc_type, upload, user):
    allowed = {"image/jpeg","image/png","image/webp","application/pdf"}
    if upload.content_type not in allowed:
        raise HTTPException(400, "Documents must be JPG, PNG, WEBP or PDF")
    data = upload.file.read(12*1024*1024 + 1)
    if len(data) > 12*1024*1024:
        raise HTTPException(400, "Each document must be under 12 MB")
    encrypted = document_cipher().encrypt(data)
    name = secrets.token_hex(20) + ".enc"
    (UPLOADS/name).write_bytes(encrypted)
    con=db()
    try:
        con.execute("""INSERT INTO vehicle_documents(vehicle_id,document_type,original_name,encrypted_path,content_type,uploaded_by,created_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (vehicle_id,doc_type,Path(upload.filename or "document").name,name,upload.content_type,user["id"],datetime.now(timezone.utc).isoformat()))
        con.commit()
    finally:
        con.close()



def current_user(request):
    uid = request.session.get("uid")
    if not uid: return None
    con = db(); user = con.execute("SELECT id,username,role,full_name,active,permissions FROM users WHERE id=?", (uid,)).fetchone(); con.close()
    if not user or not user["active"]: return None
    result = dict(user)
    try: result["permissions"] = json.loads(result.get("permissions") or "{}")
    except Exception: result["permissions"] = {}
    return result

def require_user(request, roles=None):
    user = current_user(request)
    if not user: raise HTTPException(401, "Please sign in")
    if roles and user["role"] not in roles: raise HTTPException(403, "You do not have permission")
    return user

def can(user, permission):
    if user["role"] == "admin": return True
    return bool((user.get("permissions") or {}).get(permission, False))

def need_permission(user, permission):
    if not can(user, permission): raise HTTPException(403, "Your account does not have this permission")

def audit(user, action, detail=""):
    con=db(); con.execute("INSERT INTO audit(user_id,action,detail,created_at) VALUES(?,?,?,?)",
                          (user["id"] if user else None, action, detail[:500], datetime.now(timezone.utc).isoformat()))
    con.commit(); con.close()

def safe_name(name):
    ext = Path(name or "").suffix.lower()
    if ext not in [".jpg",".jpeg",".png",".webp",".pdf"]: raise HTTPException(400,"Only JPG, PNG, WEBP or PDF files are accepted")
    return secrets.token_hex(12) + ext

def qr_payload(v):
    msg = f"DABAN|{v['record_id']}|{v['qr_token']}"
    sig = hmac.new(SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return json.dumps({"system":"DABAN-POLICE-AI","record_id":v["record_id"],"token":v["qr_token"],"signature":sig}, separators=(",",":"))

def make_qr(v, scale=8):
    qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_H, box_size=scale, border=4)
    qr.add_data(qr_payload(v)); qr.make(fit=True)
    try:
        from qrcode.image.styledpil import StyledPilImage
        from qrcode.image.styles.moduledrawers import CircleModuleDrawer
        from qrcode.image.styles.eyedrawers import SquareEyeDrawer
        img = qr.make_image(image_factory=StyledPilImage, module_drawer=CircleModuleDrawer(), eye_drawer=SquareEyeDrawer(),
                            color_mask=None, fill_color="#101a2d", back_color="white").convert("RGBA")
    except Exception:
        img = qr.make_image(fill_color="#101a2d", back_color="white").convert("RGBA")
    # Center logo is intentionally modest; standard QR geometry and quiet zone are preserved.
    if LOGO.exists():
        logo = Image.open(LOGO).convert("RGBA")
        maxw = max(36, img.width // 5)
        logo.thumbnail((maxw,maxw))
        pad = 10
        badge = Image.new("RGBA",(logo.width+pad*2,logo.height+pad*2),"white")
        badge.alpha_composite(logo,(pad,pad))
        x=(img.width-badge.width)//2; y=(img.height-badge.height)//2
        img.alpha_composite(badge,(x,y))
    # Round badge treatment: circular gold disc and dotted QR modules; retain the
    # complete standard square QR matrix so ordinary phone scanners can decode it.
    margin=34
    framed=Image.new("RGBA",(img.width+margin*2,img.height+margin*2),(0,0,0,0))
    d=ImageDraw.Draw(framed)
    d.ellipse((1,1,framed.width-2,framed.height-2),fill="#c8a94f")
    d.ellipse((8,8,framed.width-9,framed.height-9),fill="white")
    framed.alpha_composite(img,(margin,margin))
    return framed

def get_vehicle(vehicle_id):
    con=db(); v=con.execute("SELECT * FROM vehicles WHERE id=?",(vehicle_id,)).fetchone(); con.close()
    if not v: raise HTTPException(404,"Vehicle not found")
    return dict(v)

@app.get("/", response_class=HTMLResponse)
def home():
    return (STATIC/"index.html").read_text(encoding="utf-8")

@app.get("/manifest.json")
def manifest(): return FileResponse(STATIC/"manifest.json", media_type="application/manifest+json")

@app.get("/api/me")
def me(request: Request):
    u=current_user(request)
    return {"user":u}

@app.post("/api/login")
def login(request: Request, username: str=Form(...), password: str=Form(...)):
    con=db(); u=con.execute("SELECT * FROM users WHERE username=?",(username.strip(),)).fetchone(); con.close()
    if not u or not u["active"] or not pw_check(password,u["password_hash"]):
        raise HTTPException(401,"Incorrect username or password")
    request.session.clear(); request.session["uid"]=u["id"]
    user={"id":u["id"],"username":u["username"],"role":u["role"],"full_name":u["full_name"]}
    audit(user,"LOGIN","Successful login")
    return {"ok":True,"user":user}

@app.post("/api/logout")
def logout(request: Request):
    u=current_user(request); audit(u,"LOGOUT","User logged out"); request.session.clear()
    return {"ok":True}

@app.get("/api/dashboard")
def dashboard(request: Request):
    u=require_user(request,["admin"])
    con=db()
    result={
      "vehicles":con.execute("SELECT COUNT(*) n FROM vehicles").fetchone()["n"],
      "active":con.execute("SELECT COUNT(*) n FROM vehicles WHERE status='Active'").fetchone()["n"],
      "inspections":con.execute("SELECT COUNT(*) n FROM inspections").fetchone()["n"],
      "success":con.execute("SELECT COUNT(*) n FROM inspections WHERE result='VERIFIED'").fetchone()["n"],
      "failed":con.execute("SELECT COUNT(*) n FROM inspections WHERE result!='VERIFIED'").fetchone()["n"],
      "recent": [dict(r) for r in con.execute("""SELECT i.*,v.plate,u.full_name officer_name FROM inspections i
                   LEFT JOIN vehicles v ON v.id=i.vehicle_id LEFT JOIN users u ON u.id=i.officer_id
                   ORDER BY i.id DESC LIMIT 8""")],
      "latest_vehicles":[dict(r) for r in con.execute("SELECT id,plate,make,model,color,status,created_at FROM vehicles ORDER BY id DESC LIMIT 6")]
    }
    con.close(); return result

@app.get("/api/vehicles")
def vehicles(request: Request, q: str=""):
    require_user(request,["admin"])
    con=db()
    rows=con.execute("""SELECT id,record_id,plate,make,model,year,color,category,status,owner_name,created_at
                        FROM vehicles WHERE plate LIKE ? OR record_id LIKE ? OR make LIKE ? ORDER BY id DESC""",
                     (f"%{q}%",f"%{q}%",f"%{q}%")).fetchall()
    con.close(); return [dict(r) for r in rows]

@app.post("/api/vehicles")
async def create_vehicle(request: Request, plate: str=Form(...), make: str=Form(""), model: str=Form(""),
 year: str=Form(""), color: str=Form(""), category: str=Form(""), vin: str=Form(""),
 owner_name: str=Form(""), owner_phone: str=Form(""), owner_note: str=Form(""),
 national_id: str=Form(""), passport_number: str=Form(""), license_number: str=Form(""),
 school_certificate_info: str=Form(""),
 passport_document: UploadFile|None=File(None), national_id_document: UploadFile|None=File(None),
 driving_license_document: UploadFile|None=File(None), school_certificate_document: UploadFile|None=File(None),
 additional_document: UploadFile|None=File(None),
 front_photo: UploadFile|None=File(None), rear_photo: UploadFile|None=File(None),
 left_photo: UploadFile|None=File(None), right_photo: UploadFile|None=File(None)):
    u=require_user(request,["admin"])
    if not plate.strip(): raise HTTPException(400, "Registration plate is required")
    plate = plate.strip().upper()
    now=datetime.now(timezone.utc).isoformat(); record="DBN-"+secrets.token_hex(5).upper(); token=secrets.token_urlsafe(24)
    photos={}
    for key,up in [("front_photo",front_photo),("rear_photo",rear_photo),("left_photo",left_photo),("right_photo",right_photo)]:
        photos[key]=None
        if up and up.filename:
            if up.content_type not in ["image/jpeg","image/png","image/webp"]: raise HTTPException(400,"Vehicle photos must be JPG, PNG or WEBP")
            data=await up.read()
            if len(data)>8*1024*1024: raise HTTPException(400,"Each photo must be under 8 MB")
            name=safe_name(up.filename); (UPLOADS/name).write_bytes(data); photos[key]="/api/photos/"+name
    con=db()
    if con.execute("SELECT 1 FROM vehicles WHERE plate=?", (plate,)).fetchone():
        con.close()
        raise HTTPException(409, "A vehicle with this registration plate already exists")
    try:
        cur=con.execute("""INSERT INTO vehicles(record_id,qr_token,plate,make,model,year,color,category,vin,owner_name,owner_phone,owner_note,
        front_photo,rear_photo,left_photo,right_photo,status,created_at,updated_at,
        national_id,passport_number,license_number,school_certificate_info)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (record,token,plate.strip().upper(),make,model,year,color,category,vin,owner_name,owner_phone,owner_note,
         photos["front_photo"],photos["rear_photo"],photos["left_photo"],photos["right_photo"],"Active",now,now,
         national_id,passport_number,license_number,school_certificate_info))
        con.commit(); vid=cur.lastrowid
    except sqlite3.IntegrityError: con.close(); raise HTTPException(409,"Could not create vehicle record")
    con.close()
    for doc_type, up in [
      ("passport",passport_document),("national_id",national_id_document),
      ("driving_license",driving_license_document),("school_certificate",school_certificate_document),
      ("additional",additional_document)
    ]:
        if up and up.filename: save_encrypted_document(vid,doc_type,up,u)
    audit(u,"VEHICLE_CREATED",f"{record} / {plate}")
    return {"ok":True,"id":vid,"record_id":record}

@app.put("/api/vehicles/{vid}")
async def update_vehicle(vid:int, request:Request, plate:str=Form(...), make:str=Form(""), model:str=Form(""),
 year:str=Form(""), color:str=Form(""), category:str=Form(""), vin:str=Form(""),
 owner_name:str=Form(""), owner_phone:str=Form(""), owner_note:str=Form(""), status:str=Form("Active"),
 national_id:str=Form(""), passport_number:str=Form(""), license_number:str=Form(""),
 school_certificate_info:str=Form("")):
    u=require_user(request,["admin"]); get_vehicle(vid)
    if not plate.strip(): raise HTTPException(400, "Registration plate is required")
    if status not in ["Active", "Inactive", "Expired"]: raise HTTPException(400, "Invalid registration status")
    con=db()
    duplicate=con.execute("SELECT id FROM vehicles WHERE plate=? AND id<>?",(plate.strip().upper(),vid)).fetchone()
    if duplicate:
        con.close(); raise HTTPException(409, "A vehicle with this registration plate already exists")
    con.execute("""UPDATE vehicles SET plate=?,make=?,model=?,year=?,color=?,category=?,vin=?,owner_name=?,owner_phone=?,
      owner_note=?,status=?,updated_at=?,national_id=?,passport_number=?,license_number=?,school_certificate_info=? WHERE id=?""",
      (plate.strip().upper(),make,model,year,color,category,vin,owner_name,owner_phone,owner_note,status,
       datetime.now(timezone.utc).isoformat(),national_id,passport_number,license_number,school_certificate_info,vid)); con.commit(); con.close()
    audit(u,"VEHICLE_UPDATED",f"Vehicle ID {vid}"); return {"ok":True}

@app.get("/api/vehicles/{vid}")
def vehicle_detail(vid:int, request:Request):
    require_user(request); v=get_vehicle(vid)
    # Personal details are only exposed to authenticated users; demo role permissions are intentionally limited.
    con=db()
    docs=con.execute("SELECT id,document_type,original_name,created_at FROM vehicle_documents WHERE vehicle_id=? ORDER BY id DESC",(vid,)).fetchall()
    con.close()
    v["documents"]=[dict(d) for d in docs] if current_user(request)["role"]=="admin" else [
      {"document_type":d["document_type"],"available":True} for d in docs
    ]
    actor=current_user(request)
    if actor["role"] != "admin":
        need_permission(actor,"view_vehicle_basic")
        allowed = ["id","record_id","plate","make","model","year","color","category","status","created_at","updated_at"]
        if can(actor,"view_owner"): allowed += ["owner_name"]
        if can(actor,"view_photos"): allowed += ["front_photo","rear_photo","left_photo","right_photo"]
        if can(actor,"view_documents"): allowed += ["documents"]
        v = {key: v.get(key) for key in allowed}
    return v

@app.post("/api/vehicles/{vid}/documents")
async def add_vehicle_documents(vid:int, request:Request,
    passport_document:UploadFile|None=File(None), national_id_document:UploadFile|None=File(None),
    driving_license_document:UploadFile|None=File(None), school_certificate_document:UploadFile|None=File(None),
    additional_document:UploadFile|None=File(None)):
    u=require_user(request,["admin"]); get_vehicle(vid)
    added=0
    for doc_type, up in [
      ("passport",passport_document),("national_id",national_id_document),
      ("driving_license",driving_license_document),("school_certificate",school_certificate_document),
      ("additional",additional_document)
    ]:
        if up and up.filename:
            save_encrypted_document(vid,doc_type,up,u); added+=1
    audit(u,"DOCUMENTS_UPLOADED",f"Vehicle ID {vid}; count={added}")
    return {"ok":True,"uploaded":added}

@app.get("/api/photos/{filename}")
def vehicle_photo(filename: str, request: Request):
    require_user(request)
    # Only serve files that are referenced by a vehicle record; no directory traversal.
    if Path(filename).name != filename or not filename:
        raise HTTPException(404, "Photo not found")
    actor=require_user(request)
    if actor["role"] != "admin": need_permission(actor,"view_photos")
    con=db()
    row=con.execute("""SELECT 1 FROM vehicles WHERE front_photo=? OR rear_photo=? OR left_photo=? OR right_photo=?""",
                    ("/api/photos/"+filename,)*4).fetchone()
    con.close()
    target=UPLOADS/filename
    if not row or not target.is_file():
        raise HTTPException(404, "Photo not found")
    suffix=target.suffix.lower()
    media={".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",".webp":"image/webp"}.get(suffix)
    if not media: raise HTTPException(404, "Photo not found")
    return FileResponse(target, media_type=media, headers={"Cache-Control":"private, no-store"})

@app.get("/api/documents/{doc_id}")
def download_document(doc_id:int, request:Request):
    u=require_user(request)
    if u["role"] != "admin": need_permission(u,"view_documents")
    con=db(); d=con.execute("SELECT * FROM vehicle_documents WHERE id=?",(doc_id,)).fetchone(); con.close()
    if not d: raise HTTPException(404,"Document not found")
    try: data=document_cipher().decrypt((UPLOADS/d["encrypted_path"]).read_bytes())
    except (InvalidToken,FileNotFoundError): raise HTTPException(500,"Document decryption failed; check server secret and backups")
    from fastapi.responses import Response
    audit(u,"DOCUMENT_VIEWED",f"Document ID {doc_id}")
    return Response(data,media_type=d["content_type"],headers={"Content-Disposition":f'attachment; filename="{d["original_name"]}"'})

@app.post("/api/vehicles/{vid}/revoke-qr")
def revoke_qr(vid:int, request:Request):
    u=require_user(request,["admin"]); get_vehicle(vid)
    token=secrets.token_urlsafe(24)
    con=db(); con.execute("UPDATE vehicles SET qr_token=?,updated_at=? WHERE id=?",
        (token,datetime.now(timezone.utc).isoformat(),vid)); con.commit(); con.close()
    audit(u,"QR_REVOKED_AND_REISSUED",f"Vehicle ID {vid}")
    return {"ok":True,"message":"Previous QR token revoked. Generate and print the new QR label."}

@app.get("/api/vehicles/{vid}/qr.png")
def vehicle_qr(vid:int, request:Request):
    require_user(request,["admin"]); v=get_vehicle(vid); img=make_qr(v)
    buf=io.BytesIO(); img.save(buf,format="PNG"); buf.seek(0)
    from fastapi.responses import StreamingResponse
    return StreamingResponse(buf,media_type="image/png",headers={"Content-Disposition":f'attachment; filename="{v["plate"]}_DABAN_QR.png"'})

@app.get("/api/vehicles/{vid}/qr.pdf")
def vehicle_qr_pdf(vid:int, request:Request):
    require_user(request,["admin"]); v=get_vehicle(vid); img=make_qr(v,10)
    png=io.BytesIO(); img.save(png,format="PNG"); png.seek(0)
    out=io.BytesIO(); c=canvas.Canvas(out,pagesize=A4)
    c.setFont("Helvetica-Bold",20); c.drawCentredString(297,790,"DABAN POLICE AI")
    c.setFont("Helvetica",11); c.drawCentredString(297,766,f"Vehicle QR label  |  {v['plate']}")
    c.drawImage(ImageReader(png),180,440,width=234,height=234,mask="auto")
    c.setFont("Helvetica",10); c.drawCentredString(297,410,f"{v.get('make') or ''} {v.get('model') or ''}  {v.get('year') or ''}")
    c.drawCentredString(297,392,"Scan with the authorized DABAN Police mobile web application")
    c.save(); out.seek(0)
    from fastapi.responses import StreamingResponse
    return StreamingResponse(out,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="{v["plate"]}_DABAN_QR.pdf"'})

@app.get("/api/scan/{token}")
def scan(token:str, request:Request, signature:str=""):
    u=require_user(request,["admin","officer"])
    need_permission(u,"scan")
    need_permission(u,"view_vehicle_basic")
    con=db(); v=con.execute("SELECT * FROM vehicles WHERE qr_token=?",(token,)).fetchone(); con.close()
    if not v: raise HTTPException(404,"QR token is invalid or revoked")
    expected = hmac.new(SECRET.encode(), f"DABAN|{v['record_id']}|{v['qr_token']}".encode(), hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise HTTPException(403,"QR signature is invalid")
    audit(u,"QR_SCANNED",v["record_id"])
    result=dict(v)
    con=db()
    docs=con.execute("SELECT document_type FROM vehicle_documents WHERE vehicle_id=?",(v["id"],)).fetchall()
    con.close()
    result["documents"]=[{"document_type":d["document_type"],"available":True} for d in docs]
    if u["role"] != "admin":
        allowed = ["id","record_id","plate","make","model","year","color","category","status","created_at","updated_at"]
        if can(u,"view_owner"): allowed += ["owner_name"]
        if can(u,"view_photos"): allowed += ["front_photo","rear_photo","left_photo","right_photo"]
        if can(u,"view_documents"): allowed += ["documents"]
        result = {key: result.get(key) for key in allowed}
    return result

@app.post("/api/inspections")
async def create_inspection(request:Request):
    u=require_user(request,["admin","officer"]); need_permission(u,"inspect"); data=await request.json()
    plate=(data.get("plate_observed") or "").strip().upper()
    vehicle_id=data.get("vehicle_id")
    v=get_vehicle(int(vehicle_id)) if vehicle_id else None
    if not v and plate:
        con=db(); row=con.execute("SELECT * FROM vehicles WHERE plate=?",(plate,)).fetchone(); con.close()
        v=dict(row) if row else None
    notes=data.get("notes",""); checkpoint=data.get("checkpoint","")
    if not v: result="NOT_FOUND"
    elif v["status"]!="Active": result="REVIEW_REQUIRED"
    elif plate and plate != v["plate"]: result="MISMATCH"
    else: result="VERIFIED"
    now=datetime.now(timezone.utc).isoformat()
    con=db(); con.execute("""INSERT INTO inspections(vehicle_id,officer_id,result,plate_observed,notes,checkpoint,latitude,longitude,created_at)
       VALUES(?,?,?,?,?,?,?,?,?)""",(v["id"] if v else None,u["id"],result,plate,notes,checkpoint,data.get("latitude"),data.get("longitude"),now))
    con.commit(); con.close(); audit(u,"INSPECTION",f"{result} / {plate}")
    safe_vehicle = None
    if v:
        safe_vehicle = {key:v.get(key) for key in ["record_id","plate","make","model","year","color","category","status"]}
    return {"result":result,"vehicle":safe_vehicle,"message":{"VERIFIED":"Demo checks matched. Human review remains required.","MISMATCH":"Observed plate does not match this record.","REVIEW_REQUIRED":"Record is not active. Manual review required.","NOT_FOUND":"No matching demo vehicle was found."}[result]}

@app.get("/api/inspections")
def inspections(request:Request):
    actor=require_user(request)
    if actor["role"] != "admin": need_permission(actor,"view_own_history")
    con=db()
    if actor["role"] == "admin" or can(actor,"view_all_history"):
        rows=con.execute("""SELECT i.id,i.vehicle_id,i.officer_id,i.result,i.plate_observed,
           i.notes,i.checkpoint,i.created_at,v.plate,u.full_name officer_name FROM inspections i
           LEFT JOIN vehicles v ON v.id=i.vehicle_id LEFT JOIN users u ON u.id=i.officer_id
           ORDER BY i.id DESC LIMIT 300""").fetchall()
    else:
        rows=con.execute("""SELECT i.id,i.vehicle_id,i.officer_id,i.result,i.plate_observed,
           i.checkpoint,i.created_at,v.plate,u.full_name officer_name FROM inspections i
           LEFT JOIN vehicles v ON v.id=i.vehicle_id LEFT JOIN users u ON u.id=i.officer_id
           WHERE i.officer_id=? ORDER BY i.id DESC LIMIT 300""",(actor["id"],)).fetchall()
    con.close(); return [dict(r) for r in rows]

@app.get("/api/audit")
def audit_log(request:Request):
    require_user(request,["admin"])
    con=db(); rows=con.execute("""SELECT a.*,u.username FROM audit a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 200""").fetchall()
    con.close(); return [dict(r) for r in rows]

@app.get("/api/users")
def users(request:Request):
    require_user(request,["admin"])
    con=db(); rows=con.execute("SELECT id,username,role,full_name,active FROM users ORDER BY id").fetchall(); con.close()
    return [dict(r) for r in rows]

@app.post("/api/users")
def add_user(request:Request, username:str=Form(...), password:str=Form(...), full_name:str=Form(...), role:str=Form(...)):
    u=require_user(request,["admin"])
    if role not in ["admin","officer"] or len(password)<10: raise HTTPException(400,"Choose a valid role and a password of at least 10 characters")
    con=db()
    default_perms={"scan":True,"view_vehicle_basic":True,"view_owner":False,"view_photos":False,"view_documents":False,"inspect":True,"view_own_history":True,"view_all_history":False}
    try: con.execute("INSERT INTO users(username,password_hash,role,full_name,permissions) VALUES(?,?,?,?,?)",(username.strip(),pw_hash(password),role,full_name.strip(),json.dumps(default_perms if role=="officer" else {}))); con.commit()
    except sqlite3.IntegrityError: con.close(); raise HTTPException(409,"Username already exists")
    con.close(); audit(u,"USER_CREATED",username); return {"ok":True}

@app.get("/api/users/{user_id}/permissions")
def get_user_permissions(user_id:int, request:Request):
    require_user(request,["admin"])
    con=db(); row=con.execute("SELECT id,username,role,permissions FROM users WHERE id=?",(user_id,)).fetchone(); con.close()
    if not row: raise HTTPException(404,"Account not found")
    try: perms=json.loads(row["permissions"] or "{}")
    except Exception: perms={}
    return {"id":row["id"],"username":row["username"],"role":row["role"],"permissions":perms}

@app.put("/api/users/{user_id}/permissions")
async def update_user_permissions(user_id:int, request:Request):
    actor=require_user(request,["admin"]); data=await request.json()
    allowed={"scan","view_vehicle_basic","view_owner","view_photos","view_documents","inspect","view_own_history","view_all_history"}
    if not isinstance(data,dict) or set(data)-allowed or any(type(v) is not bool for v in data.values()):
        raise HTTPException(400,"Invalid permission settings")
    con=db(); target=con.execute("SELECT id,role,username FROM users WHERE id=?",(user_id,)).fetchone()
    if not target: con.close(); raise HTTPException(404,"Account not found")
    if target["role"]=="admin": con.close(); raise HTTPException(400,"Administrator permissions cannot be restricted here")
    current={k:False for k in allowed}; current.update(data)
    con.execute("UPDATE users SET permissions=? WHERE id=?",(json.dumps(current),user_id)); con.commit(); con.close()
    audit(actor,"OFFICER_PERMISSIONS_UPDATED",target["username"])
    return {"ok":True,"permissions":current}

@app.patch("/api/users/{user_id}/status")
def set_user_status(user_id: int, request: Request, active: int = Form(...)):
    actor=require_user(request,["admin"])
    if active not in (0,1): raise HTTPException(400,"Invalid account status")
    con=db()
    target=con.execute("SELECT id,username,role,active FROM users WHERE id=?",(user_id,)).fetchone()
    if not target:
        con.close(); raise HTTPException(404,"Account not found")
    if user_id == actor["id"] and active == 0:
        con.close(); raise HTTPException(400,"You cannot disable your own account")
    if target["role"] == "admin" and active == 0:
        count=con.execute("SELECT COUNT(*) n FROM users WHERE role='admin' AND active=1").fetchone()["n"]
        if count <= 1:
            con.close(); raise HTTPException(400,"At least one active administrator must remain")
    con.execute("UPDATE users SET active=? WHERE id=?",(active,user_id))
    con.commit(); con.close()
    audit(actor,"USER_DISABLED" if not active else "USER_ENABLED",target["username"])
    return {"ok":True,"active":bool(active)}

@app.get("/api/export.csv")
def export_csv(request:Request):
    require_user(request,["admin"])
    con=db(); rows=con.execute("SELECT record_id,plate,make,model,year,color,category,owner_name,status,created_at FROM vehicles ORDER BY id").fetchall(); con.close()
    out=io.StringIO(); w=csv.writer(out); w.writerow(rows[0].keys() if rows else ["record_id","plate","make","model","year","color","category","owner_name","status","created_at"])
    for r in rows: w.writerow(list(r))
    from fastapi.responses import StreamingResponse
    return StreamingResponse(iter([out.getvalue()]),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=daban_vehicles.csv"})

@app.get("/health")
def health(): return {"status":"ok","application":"DABAN POLICE AI","mode":"college demonstration"}
