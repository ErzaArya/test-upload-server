import os
import asyncio
import shutil
from datetime import datetime, timedelta
from typing import Optional, Dict

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, WebSocket, WebSocketDisconnect
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker, relationship, Session
from pydantic import BaseModel

# =============================
# Config
# =============================
SECRET_KEY = os.getenv("SECRET_KEY", "super-secret-key")  # set in Render env
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))

# IMPORTANT: DB path from env for Render persistent disk
DATABASE_URL = os.getenv("DB_URL", "sqlite:///./app.db")

UPLOAD_DIR = "./uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

# =============================
# DB Setup
# =============================
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)

class Upload(Base):
    __tablename__ = "uploads"
    id = Column(Integer, primary_key=True)
    session_id = Column(String, index=True)   # allow multiple per session
    filename = Column(String)
    owner_id = Column(Integer, ForeignKey("users.id"))
    timestamp = Column(DateTime, default=datetime.utcnow)
    user = relationship("User")

Base.metadata.create_all(bind=engine)

# =============================
# Security
# =============================
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/login")

def verify_password(plain, hashed):
    return pwd_context.verify(plain, hashed)

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_user(db, username: str):
    return db.query(User).filter(User.username == username).first()

def authenticate_user(db, username: str, password: str):
    user = get_user(db, username)
    if not user or not verify_password(password, user.hashed_password):
        return None
    return user

async def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    credentials_exception = HTTPException(status_code=401, detail="Invalid token")
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = get_user(db, username)
    if user is None:
        raise credentials_exception
    return user

# =============================
# Pydantic Schemas
# =============================
class Token(BaseModel):
    access_token: str
    token_type: str

# =============================
# FastAPI App
# =============================
app = FastAPI(title="Zip Upload Server (Render Ready)")

# In-memory progress tracker
upload_progress: Dict[str, Dict] = {}

# Seed a test user
@app.on_event("startup")
def seed_user():
    with SessionLocal() as db:
        if not get_user(db, "admin"):
            db.add(User(username="admin", hashed_password=get_password_hash("password")))
            db.commit()

# -----------------------------
# Auth
# -----------------------------
@app.post("/login", response_model=Token)
def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token = create_access_token({"sub": user.username}, access_token_expires)
    return {"access_token": token, "token_type": "bearer"}

# -----------------------------
# File Upload (with progress tracking)
# -----------------------------
@app.post("/upload")
async def upload_zip(
    session_id: str = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if not file.filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only .zip files allowed")

    save_path = os.path.join(UPLOAD_DIR, f"{session_id}_{file.filename}")
    upload_progress[session_id] = {"sent": 0, "total": 0, "done": False, "error": None}

    try:
        with open(save_path, "wb") as buffer:
            while True:
                chunk = await file.read(1024 * 1024)  # 1MB
                if not chunk:
                    break
                buffer.write(chunk)
                upload_progress[session_id]["sent"] += len(chunk)

        db.add(Upload(session_id=session_id, filename=file.filename, owner_id=current_user.id))
        db.commit()

        upload_progress[session_id]["done"] = True
        return {"status": "success", "session_id": session_id, "filename": file.filename}
    except Exception as e:
        upload_progress[session_id]["error"] = str(e)
        raise

# -----------------------------
# List Uploads
# -----------------------------
@app.get("/uploads")
def list_uploads(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(Upload).filter(Upload.owner_id == current_user.id).all()
    return [{"session_id": r.session_id, "filename": r.filename, "timestamp": r.timestamp} for r in rows]

# -----------------------------
# WebSocket for progress
# -----------------------------
@app.websocket("/ws/progress/{session_id}")
async def websocket_progress(websocket: WebSocket, session_id: str):
    await websocket.accept()
    try:
        while True:
            if session_id in upload_progress:
                await websocket.send_json({"upload_id": session_id, **upload_progress[session_id]})
                if upload_progress[session_id].get("done") or upload_progress[session_id].get("error"):
                    break
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        pass
    finally:
        await websocket.close()
