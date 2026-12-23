import os, re, unicodedata, secrets
from pathlib import Path
from contextlib import asynccontextmanager
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Request, Depends, Form, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import select, desc, func
from starlette.middleware.sessions import SessionMiddleware
from .database import Base, engine, get_db, SessionLocal
from .models import User, Post, Category, Comment, Like, Follow, Notification
from .security import hash_password, verify_password

BASE = Path(__file__).resolve().parent
UPLOAD_DIR = BASE / "static" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "bai-viet"

def current_user(request: Request, db: Session):
    uid = request.session.get("user_id")
    user = db.get(User, uid) if uid else None
    return user if user and user.is_active else None

def require_user(request: Request, db: Session):
    user = current_user(request, db)
    if not user:
        raise HTTPException(303, headers={"Location": "/dang-nhap"})
    return user

def require_admin(request: Request, db: Session):
    user = require_user(request, db)
    if not user.is_admin:
        raise HTTPException(403, "Bạn không có quyền quản trị.")
    return user

def render(request, template, **context):
    return templates.TemplateResponse(template, {"request": request, "user": context.pop("user", None), **context})

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        username = os.getenv("ADMIN_USERNAME", "admin").strip()
        password = os.getenv("ADMIN_PASSWORD", "")
        if password and not db.scalar(select(User).where(User.username == username)):
            db.add(User(username=username, display_name="Quản trị viên", password_hash=hash_password(password), is_admin=True))
            db.commit()
        if not db.scalar(select(Category)):
            for name in ["Tâm sự", "Nhật ký", "Chiêm nghiệm", "Đạo học", "Tản văn", "Quan điểm", "Khác"]:
                db.add(Category(name=name, slug=slugify(name)))
            db.commit()
    yield

app = FastAPI(title="Nhật ký của tôi", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=os.getenv("SECRET_KEY", "unsafe-local-dev-key-change-me"), same_site="lax", https_only=os.getenv("HTTPS_ONLY", "0") == "1")
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE / "templates"))

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = "", db: Session = Depends(get_db)):
    """Trang chủ hiển thị các chuyên mục; tìm kiếm mới hiển thị danh sách bài phù hợp."""
    user = current_user(request, db)
    categories = db.scalars(select(Category).order_by(Category.name, Category.id)).all()
    category_counts = dict(db.execute(
        select(Post.category_id, func.count(Post.id))
        .where(Post.is_public == True, Post.is_draft == False, Post.category_id.is_not(None))
        .group_by(Post.category_id)
    ).all())

    search_posts = []
    if q.strip():
        search_posts = db.scalars(
            select(Post).options(joinedload(Post.category), joinedload(Post.author))
            .where(Post.is_public == True, Post.is_draft == False,
                   Post.title.ilike(f"%{q.strip()[:80]}%"))
            .order_by(desc(Post.created_at), desc(Post.id)).limit(60)
        ).all()

    return render(request, "home.html", categories=categories,
                  category_counts=category_counts, search_posts=search_posts,
                  q=q, user=user)

@app.get("/chuyen-muc/{slug}", response_class=HTMLResponse)
def category_page(slug: str, request: Request, db: Session = Depends(get_db)):
    category = db.scalar(select(Category).where(Category.slug == slug))
    if not category:
        raise HTTPException(404, "Không tìm thấy chuyên mục.")

    # Chỉ đánh số các bài công khai đang hiển thị trong chuyên mục.
    # Số 1 là bài được tạo sớm nhất; khi chuyển chuyên mục, thứ tự tự tính lại.
    posts = db.scalars(
        select(Post).options(joinedload(Post.author), joinedload(Post.category))
        .where(Post.category_id == category.id,
               Post.is_public == True, Post.is_draft == False)
        .order_by(Post.created_at, Post.id)
    ).all()
    post_numbers = {post.id: index for index, post in enumerate(posts, start=1)}
    return render(request, "category.html", category=category, posts=posts,
                  post_numbers=post_numbers, user=current_user(request, db))

@app.get("/bai/{slug}", response_class=HTMLResponse)
def read_post(slug: str, request: Request, db: Session = Depends(get_db)):
    post = db.scalar(select(Post).options(joinedload(Post.category), joinedload(Post.author)).where(Post.slug == slug))
    user = current_user(request, db)
    if not post or (not post.is_public and not (user and (user.is_admin or user.id == post.author_id))):
        raise HTTPException(404, "Không tìm thấy bài viết.")
    post.views += 1
    db.commit()
    comments = db.scalars(select(Comment).options(joinedload(Comment.author)).where(Comment.post_id == post.id, Comment.approved == True, Comment.parent_id == None).order_by(Comment.created_at)).all()
    liked = bool(user and db.scalar(select(Like.id).where(Like.user_id == user.id, Like.post_id == post.id)))
    return render(request, "post.html", post=post, comments=comments, liked=liked, user=user)

@app.get("/dang-ky", response_class=HTMLResponse)
def register_page(request: Request):
    return render(request, "auth.html", mode="register", error=None)

@app.post("/dang-ky")
def register(request: Request, username: str = Form(...), display_name: str = Form(...), password: str = Form(...), confirm: str = Form(...), db: Session = Depends(get_db)):
    username, display_name = username.strip().lower(), display_name.strip()
    error = None
    if not re.fullmatch(r"[a-z0-9_]{3,40}", username): error = "Tên đăng nhập dùng 3–40 ký tự: chữ thường, số hoặc dấu gạch dưới."
    elif not 2 <= len(display_name) <= 80: error = "Tên hiển thị cần từ 2 đến 80 ký tự."
    elif len(password) < 10: error = "Mật khẩu cần ít nhất 10 ký tự."
    elif password != confirm: error = "Hai mật khẩu chưa khớp."
    elif db.scalar(select(User).where(User.username == username)): error = "Tên đăng nhập đã được sử dụng."
    if error:
        return render(request, "auth.html", mode="register", error=error)
    user = User(username=username, display_name=display_name, password_hash=hash_password(password))
    db.add(user); db.commit()
    request.session.clear(); request.session["user_id"] = user.id
    return RedirectResponse("/tai-khoan", status_code=303)

@app.get("/dang-nhap", response_class=HTMLResponse)
def login_page(request: Request):
    return render(request, "auth.html", mode="login", error=None)

@app.post("/dang-nhap")
def login(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == username.strip().lower(), User.is_active == True))
    if not user or not verify_password(password, user.password_hash):
        return render(request, "auth.html", mode="login", error="Tên đăng nhập hoặc mật khẩu chưa đúng.")
    request.session.clear(); request.session["user_id"] = user.id
    return RedirectResponse("/quan-tri" if user.is_admin else "/tai-khoan", status_code=303)

@app.post("/dang-xuat")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)

@app.get("/tai-khoan", response_class=HTMLResponse)
def account(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    posts = db.scalars(select(Post).where(Post.author_id == user.id).order_by(desc(Post.updated_at))).all()
    notifications = db.scalars(select(Notification).where(Notification.user_id == user.id).order_by(desc(Notification.created_at)).limit(30)).all()
    follower_count = db.scalar(select(func.count(Follow.id)).where(Follow.following_id == user.id))
    following_count = db.scalar(select(func.count(Follow.id)).where(Follow.follower_id == user.id))
    return render(request, "account.html", user=user, posts=posts, notifications=notifications, follower_count=follower_count, following_count=following_count)

@app.post("/tai-khoan/cap-nhat")
def update_account(request: Request, display_name: str = Form(...), bio: str = Form(""), db: Session = Depends(get_db)):
    user = require_user(request, db)
    display_name = display_name.strip()
    if not 2 <= len(display_name) <= 80 or len(bio) > 500:
        raise HTTPException(400, "Thông tin hồ sơ không hợp lệ.")
    user.display_name, user.bio = display_name, bio.strip()
    db.commit()
    return RedirectResponse("/tai-khoan", status_code=303)

@app.post("/tai-khoan/anh-dai-dien")
async def avatar_upload(request: Request, avatar: UploadFile = File(...), db: Session = Depends(get_db)):
    user = require_user(request, db)
    allowed = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
    if avatar.content_type not in allowed: raise HTTPException(400, "Chỉ nhận ảnh JPG, PNG hoặc WEBP.")
    data = await avatar.read()
    limit = int(os.getenv("MAX_UPLOAD_MB", "5")) * 1024 * 1024
    if len(data) > limit: raise HTTPException(400, "Ảnh vượt quá dung lượng cho phép.")
    filename = f"avatar_{user.id}_{secrets.token_hex(8)}{allowed[avatar.content_type]}"
    (UPLOAD_DIR / filename).write_bytes(data)
    user.avatar = f"/static/uploads/{filename}"
    db.commit()
    return RedirectResponse("/tai-khoan", status_code=303)

@app.get("/nguoi-dung/{username}", response_class=HTMLResponse)
def public_profile(username: str, request: Request, db: Session = Depends(get_db)):
    profile = db.scalar(select(User).where(User.username == username, User.is_active == True))
    if not profile: raise HTTPException(404)
    viewer = current_user(request, db)
    posts = db.scalars(select(Post).options(joinedload(Post.category)).where(Post.author_id == profile.id, Post.is_public == True, Post.is_draft == False).order_by(desc(Post.created_at))).all()
    followers = db.scalar(select(func.count(Follow.id)).where(Follow.following_id == profile.id))
    following = db.scalar(select(func.count(Follow.id)).where(Follow.follower_id == profile.id))
    is_following = bool(viewer and viewer.id != profile.id and db.scalar(select(Follow.id).where(Follow.follower_id == viewer.id, Follow.following_id == profile.id)))
    return render(request, "profile.html", profile=profile, posts=posts, followers=followers, following=following, is_following=is_following, user=viewer)

@app.post("/nguoi-dung/{username}/theo-doi")
def follow_user(username: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    target = db.scalar(select(User).where(User.username == username, User.is_active == True))
    if not target or target.id == user.id: raise HTTPException(400)
    existing = db.scalar(select(Follow).where(Follow.follower_id == user.id, Follow.following_id == target.id))
    if existing:
        db.delete(existing)
    else:
        db.add(Follow(follower_id=user.id, following_id=target.id))
        db.add(Notification(user_id=target.id, message=f"{user.display_name or user.username} đã theo dõi bạn.", url=f"/nguoi-dung/{user.username}"))
    db.commit()
    return RedirectResponse(f"/nguoi-dung/{username}", status_code=303)

@app.get("/viet-bai", response_class=HTMLResponse)
def editor(request: Request, post_id: int = 0, db: Session = Depends(get_db)):
    user = require_user(request, db)
    post = db.get(Post, post_id) if post_id else None
    if post and post.author_id != user.id and not user.is_admin: raise HTTPException(403)
    categories = db.scalars(select(Category).order_by(Category.name)).all()
    return render(request, "editor.html", post=post, categories=categories, user=user)

@app.post("/viet-bai")
def save_post(request: Request, title: str = Form(...), excerpt: str = Form(""), content: str = Form(...), category_id: int = Form(...), visibility: str = Form("draft"), post_id: int = Form(0), db: Session = Depends(get_db)):
    user = require_user(request, db)
    title, content = title.strip(), content.strip()
    category = db.get(Category, category_id)
    if not title or len(title) > 200 or not content or not category: raise HTTPException(400, "Thiếu hoặc sai dữ liệu bài viết.")
    post = db.get(Post, post_id) if post_id else None
    if post and post.author_id != user.id and not user.is_admin: raise HTTPException(403)
    if not post:
        base = slugify(title); slug = base; i = 2
        while db.scalar(select(Post).where(Post.slug == slug)):
            slug = f"{base}-{i}"; i += 1
        post = Post(slug=slug, author_id=user.id)
        db.add(post)
    post.title, post.excerpt, post.content, post.category_id = title, excerpt.strip()[:350], content, category.id
    post.is_draft = visibility == "draft"
    post.is_public = visibility == "public"
    db.commit()
    return RedirectResponse(f"/bai/{post.slug}" if post.is_public else "/tai-khoan", status_code=303)

@app.post("/bai/{slug}/thich")
def toggle_like(slug: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    post = db.scalar(select(Post).where(Post.slug == slug, Post.is_public == True))
    if not post: raise HTTPException(404)
    existing = db.scalar(select(Like).where(Like.user_id == user.id, Like.post_id == post.id))
    if existing: db.delete(existing)
    else:
        db.add(Like(user_id=user.id, post_id=post.id))
        if post.author_id != user.id:
            db.add(Notification(user_id=post.author_id, message=f"{user.display_name or user.username} đã thích bài viết “{post.title[:80]}”.", url=f"/bai/{post.slug}"))
    db.commit()
    return RedirectResponse(f"/bai/{slug}", status_code=303)

@app.post("/bai/{slug}/binh-luan")
def add_comment(slug: str, request: Request, content: str = Form(...), parent_id: int = Form(0), db: Session = Depends(get_db)):
    user = require_user(request, db)
    post = db.scalar(select(Post).where(Post.slug == slug, Post.is_public == True))
    if not post or not content.strip() or len(content) > 4000: raise HTTPException(400, "Bình luận không hợp lệ.")
    parent = db.get(Comment, parent_id) if parent_id else None
    if parent and (parent.post_id != post.id or parent.parent_id is not None): raise HTTPException(400)
    comment = Comment(content=content.strip(), author_id=user.id, post_id=post.id, parent_id=parent.id if parent else None)
    db.add(comment)
    if post.author_id != user.id:
        db.add(Notification(user_id=post.author_id, message=f"{user.display_name or user.username} đã bình luận bài viết “{post.title[:80]}”.", url=f"/bai/{post.slug}"))
    db.commit()
    return RedirectResponse(f"/bai/{slug}#binh-luan", status_code=303)

@app.get("/quan-tri", response_class=HTMLResponse)
def admin(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    posts = db.scalars(select(Post).options(joinedload(Post.author), joinedload(Post.category)).order_by(desc(Post.created_at))).all()
    # Số thứ tự được tính riêng trong từng chuyên mục, bài cũ nhất là số 1.
    # Bài chưa thuộc chuyên mục sẽ không có số thứ tự.
    ordered_category_posts = db.execute(
        select(Post.id, Post.category_id)
        .where(Post.category_id.is_not(None))
        .order_by(Post.category_id, Post.created_at, Post.id)
    ).all()
    category_counters = {}
    post_numbers = {}
    for post_id, category_id in ordered_category_posts:
        category_counters[category_id] = category_counters.get(category_id, 0) + 1
        post_numbers[post_id] = category_counters[category_id]
    categories = db.scalars(select(Category).order_by(Category.name)).all()
    comments = db.scalars(select(Comment).options(joinedload(Comment.post), joinedload(Comment.author)).order_by(desc(Comment.created_at)).limit(100)).all()
    users = db.scalars(select(User).order_by(desc(User.created_at)).limit(100)).all()
    return render(request, "admin.html", user=user, posts=posts, post_numbers=post_numbers, categories=categories, comments=comments, users=users)

@app.post("/quan-tri/chuyen-muc-moi")
def create_category(request: Request, name: str = Form(...), db: Session = Depends(get_db)):
    require_admin(request, db)
    name = name.strip()
    if name and len(name) <= 100 and not db.scalar(select(Category).where(Category.name == name)):
        base = slugify(name); slug = base; i = 2
        while db.scalar(select(Category).where(Category.slug == slug)):
            slug = f"{base}-{i}"; i += 1
        db.add(Category(name=name, slug=slug)); db.commit()
    return RedirectResponse("/quan-tri#chuyen-muc", status_code=303)

@app.post("/quan-tri/chuyen-muc/{category_id}/sua")
def rename_category(category_id: int, request: Request, name: str = Form(...), db: Session = Depends(get_db)):
    require_admin(request, db)
    category = db.get(Category, category_id)
    name = name.strip()
    if category and name and len(name) <= 100:
        duplicate = db.scalar(select(Category).where(Category.name == name, Category.id != category_id))
        if not duplicate:
            base = slugify(name)
            slug = base
            i = 2
            while db.scalar(select(Category).where(Category.slug == slug, Category.id != category_id)):
                slug = f"{base}-{i}"
                i += 1
            category.name = name
            category.slug = slug
            db.commit()
    return RedirectResponse("/quan-tri#chuyen-muc", status_code=303)

@app.post("/quan-tri/chuyen-muc/chuyen-bai")
def bulk_move_posts(request: Request, category_id: int = Form(...), post_ids: list[int] = Form([]), db: Session = Depends(get_db)):
    require_admin(request, db)
    category = db.get(Category, category_id)
    if category and post_ids:
        posts = db.scalars(select(Post).where(Post.id.in_(set(post_ids)))).all()
        for post in posts:
            post.category_id = category.id
        db.commit()
    return RedirectResponse("/quan-tri#bai-viet", status_code=303)

@app.post("/quan-tri/bai/{post_id}/xoa")
def delete_post(post_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    post = db.get(Post, post_id)
    if post: db.delete(post); db.commit()
    return RedirectResponse("/quan-tri#bai-viet", status_code=303)

@app.post("/quan-tri/binh-luan/{comment_id}/xoa")
def remove_comment(comment_id: int, request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    comment = db.get(Comment, comment_id)
    if comment: db.delete(comment); db.commit()
    return RedirectResponse("/quan-tri#binh-luan", status_code=303)

@app.post("/quan-tri/nguoi-dung/{user_id}/khoa")
def toggle_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    admin_user = require_admin(request, db)
    target = db.get(User, user_id)
    if target and target.id != admin_user.id and not target.is_admin:
        target.is_active = not target.is_active; db.commit()
    return RedirectResponse("/quan-tri#nguoi-dung", status_code=303)

@app.post("/thong-bao/da-doc")
def mark_notifications(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    db.query(Notification).filter(Notification.user_id == user.id).update({"is_read": True})
    db.commit()
    return RedirectResponse("/tai-khoan#thong-bao", status_code=303)
