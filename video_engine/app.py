# -*- coding: utf-8 -*-
"""AI MEDIA PRO Video Engine Lite 1.0.7 — Streamlit edition, free local-style montage."""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import tempfile
import time
import traceback
from pathlib import Path
import sys

import imageio_ffmpeg
import streamlit as st
from PIL import Image, ImageDraw, ImageFont, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from branding import load_brand_logo, overlay_brand_logo
from video_engine.video_overlay import render_video_overlay_mode
from yandex_disk_bridge import (
    DEFAULT_BRIDGE_URL,
    get_file_from_yandex_disk,
    list_yandex_disk_files,
)

APP_VERSION = "1.1.0"
FORMATS = {
    "Вертикальный 9:16 — HD (720×1280)": (720, 1280),
    "Вертикальный 9:16 — Full HD (1080×1920)": (1080, 1920),
    "Горизонтальный 16:9 — HD (1280×720)": (1280, 720),
    "Горизонтальный 16:9 — Full HD (1920×1080)": (1920, 1080),
    "Квадрат 1:1 — HD (720×720)": (720, 720),
    "Квадрат 1:1 — Full HD (1080×1080)": (1080, 1080),
    "Вертикальный 9:16 — 4K UHD (2160×3840)": (2160, 3840),
    "Горизонтальный 16:9 — 4K UHD (3840×2160)": (3840, 2160),
}
st.set_page_config(page_title="AI MEDIA PRO — Video Engine Lite", page_icon="🎬", layout="wide")
st.markdown("""
<style>
.stApp {background: linear-gradient(145deg,#08101f 0%,#101d35 55%,#17132f 100%); color:#f4f7ff;}
[data-testid="stHeader"] {background:transparent;}
section[data-testid="stSidebar"] {background:#101827;}
/* Высокий контраст для полей, подписей и списка файлов */
.stApp, .stApp p, .stApp label, .stApp [data-testid="stMarkdown"],
.stApp [data-testid="stCaption"], .stApp [data-testid="stFileUploader"],
.stApp [data-testid="stWidgetLabel"] {color:#f1f5ff !important;}
.stApp input, .stApp textarea, .stApp [data-baseweb="select"] > div,
.stApp [data-baseweb="input"] > div, .stApp [data-baseweb="textarea"] > div {
  background:#192a43 !important; color:#ffffff !important;
  -webkit-text-fill-color:#ffffff !important; caret-color:#ffffff !important;
  border-color:#668bb8 !important;
}
/* Поле «Описание»: тёмный текст на светлом фоне для гарантированной читаемости. */
.stApp [data-testid="stTextArea"] div[data-baseweb="textarea"],
.stApp [data-baseweb="textarea"] {
  background:#f3f6fb !important;
  border:1px solid #8bb5e5 !important;
}
.stApp [data-testid="stTextArea"] textarea,
.stApp [data-baseweb="textarea"] textarea,
.stApp textarea {
  background:#f3f6fb !important;
  color:#17243a !important;
  -webkit-text-fill-color:#17243a !important;
  caret-color:#17243a !important;
  opacity:1 !important;
  font-size:16px !important;
  visibility:visible !important;
}
.stApp [data-testid="stTextArea"] textarea::placeholder,
.stApp [data-baseweb="textarea"] textarea::placeholder,
.stApp textarea::placeholder {
  color:#52647c !important;
  -webkit-text-fill-color:#52647c !important;
  opacity:1 !important;
}
.stApp [data-testid="stTextArea"] textarea:focus,
.stApp [data-baseweb="textarea"] textarea:focus {
  background:#ffffff !important;
  color:#17243a !important;
  -webkit-text-fill-color:#17243a !important;
  border-color:#3979bd !important;
  outline:none !important;
  box-shadow:0 0 0 2px rgba(57,121,189,.2) !important;
}
.stApp [data-testid="stFileUploader"] section {background:#172840 !important;border:1px dashed #7da7d5 !important;}
.stApp [data-testid="stFileUploader"] small, .stApp [data-testid="stFileUploader"] span {color:#e5edfb !important;}
/* Информационный блок st.info под заголовком: светлый фон и тёмно-синий текст. */
/* Единый контраст для всех информационных сообщений Streamlit: info, success, warning, error. */
.stApp div[data-testid="stAlert"] {
  background:#eaf2ff !important;
  border:1px solid #8fb4e2 !important;
  color:#17365d !important;
}
.stApp div[data-testid="stAlert"] *,
.stApp div[data-testid="stAlert"] p,
.stApp div[data-testid="stAlert"] span,
.stApp div[data-testid="stAlert"] div,
.stApp div[data-testid="stAlert"] [data-testid="stMarkdownContainer"],
.stApp div[data-testid="stAlert"] [data-testid="stMarkdownContainer"] p {
  color:#17365d !important;
  -webkit-text-fill-color:#17365d !important;
  opacity:1 !important;
}
.stApp div[data-testid="stAlert"] svg {
  color:#245b91 !important;
  fill:#245b91 !important;
}
.stApp [data-testid="stCaption"] {color:#c5d3e8 !important;}
.stApp [data-testid="stMarkdown"] code {color:#fff !important;background:#263a58 !important;}
div.stButton > button, div.stDownloadButton > button {border-radius:9px;border:1px solid #78a9dc;color:#ffffff;background:#203b60;}
div.stButton > button:hover, div.stDownloadButton > button:hover {border-color:#b7d8ff;background:#2c507b;color:#ffffff;}
.small-note {color:#c5d3e8;font-size:.95rem;}
</style>
""", unsafe_allow_html=True)

def get_font(size: int, bold: bool = False):
    # Ищем шрифт с полноценной кириллицей в Windows и Linux/Streamlit Cloud.
    filename = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidates = []
    if os.name == "nt":
        candidates += [
            r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        ]
    project_fonts = Path(__file__).resolve().parent / "fonts"
    candidates += [
        str(project_fonts / filename),
        f"/usr/share/fonts/truetype/dejavu/{filename}",
        f"/usr/share/fonts/dejavu/{filename}",
        f"/usr/share/fonts/truetype/liberation2/{'LiberationSans-Bold.ttf' if bold else 'LiberationSans-Regular.ttf'}",
        str(Path(ImageFont.__file__).resolve().parent / "fonts" / filename),
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, max(10, int(size)))
            except Exception:
                pass
    # Последняя попытка: Pillow может найти DejaVuSans по имени в окружении.
    try:
        return ImageFont.truetype(filename, max(10, int(size)))
    except Exception as exc:
        raise RuntimeError(
            "Не удалось загрузить DejaVu Sans. Проверьте установку системного пакета fonts-dejavu-core и путь к файлу шрифта."
        ) from exc

def wrap_text(draw, text, font, max_width):
    result = []
    for paragraph in str(text).splitlines() or [""]:
        words, line = paragraph.split(), ""
        for word in words:
            test = (line + " " + word).strip()
            if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
                line = test
            else:
                if line:
                    result.append(line)
                if draw.textbbox((0, 0), word, font=font)[2] > max_width:
                    part = ""
                    for char in word:
                        if draw.textbbox((0, 0), part + char, font=font)[2] > max_width and part:
                            result.append(part)
                            part = char
                        else:
                            part += char
                    line = part
                else:
                    line = word
        if line:
            result.append(line)
    return result

def cover_image(path, size, zoom=1.0, panx=0.0, pany=0.0, frame_time=0.0):
    with Image.open(path) as source:
        if source.format == "GIF" and getattr(source, "n_frames", 1) > 1:
            # Воспроизводим нужный кадр GIF по времени; длительность кадров берём из метаданных.
            frame_durations = []
            for frame_no in range(source.n_frames):
                source.seek(frame_no)
                frame_durations.append(max(20, int(source.info.get("duration", 100) or 100)))
            total_ms = sum(frame_durations)
            target_ms = int(max(0.0, frame_time) * 1000) % max(1, total_ms)
            elapsed = 0
            selected = 0
            for frame_no, frame_ms in enumerate(frame_durations):
                if target_ms < elapsed + frame_ms:
                    selected = frame_no
                    break
                elapsed += frame_ms
            source.seek(selected)
            rgba = source.convert("RGBA")
            # Прозрачные области GIF компонуем на фирменный тёмный фон.
            background = Image.new("RGBA", rgba.size, (7, 13, 29, 255))
            background.alpha_composite(rgba)
            im = background.convert("RGB")
        else:
            im = ImageOps.exif_transpose(source).convert("RGB")
    w, h = size
    scale = max(w / im.width, h / im.height) * zoom
    nw, nh = max(w, int(im.width * scale)), max(h, int(im.height * scale))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    extra_x, extra_y = max(0, nw - w), max(0, nh - h)
    x = int(extra_x * min(1, max(0, .5 + .42 * panx)))
    y = int(extra_y * min(1, max(0, .5 + .42 * pany)))
    return im.crop((x, y, x + w, y + h))

class VideoRenderer:
    """Pillow frame compositor + FFmpeg H.264 exporter; no paid AI services."""
    def __init__(self, cfg, progress=lambda n: None):
        self.c, self.progress = cfg, progress
        self.brand_logo = load_brand_logo() if cfg.get("brand_watermark", False) else None

    def frame(self, t):
        c = self.c
        w, h = c["size"]
        duration, images = c["duration"], c["images"]
        trans = min(.7, max(0.0, c["transition"]))
        base = Image.new("RGB", (w, h), (7, 13, 29))
        if images:
            n = len(images)
            seg = duration / n
            idx = min(n - 1, int(t / seg))
            local = (t - idx * seg) / seg
            try:
                a = cover_image(images[idx], (w, h), 1.0 + .07 * local,
                                math.sin(t * .35 + idx), math.cos(t * .27 + idx),
                                frame_time=local * seg)
                base = a
                if trans > 0 and idx < n - 1 and local > 1 - trans / seg:
                    alpha = min(1, max(0, (local - (1 - trans / seg)) / (trans / seg)))
                    transition_elapsed = max(0.0, (local - (1 - trans / seg)) * seg)
                    b = cover_image(images[idx + 1], (w, h), 1.0 + .07 * alpha,
                                    math.sin(t * .35 + idx + 1), math.cos(t * .27 + idx + 1),
                                    frame_time=transition_elapsed)
                    base = Image.blend(a, b, alpha)
                base = Image.blend(base, Image.new("RGB", (w, h), (0, 0, 0)), .34)
            except Exception as exc:
                st.warning(f"Не удалось обработать один из кадров: {exc}")
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        margin = max(18, int(w * .045))
        d.rounded_rectangle((margin, margin, w-margin, h-margin),
                            radius=max(12, int(w*.025)), outline=(125,190,255,110),
                            width=max(1, w//700))
        for i in range(12):
            x, y = int((i*149+t*38) % w), int((i*239+t*23) % h)
            r = max(2, w//450)
            d.ellipse((x-r, y-r, x+r, y+r), fill=(115,190,255,75))

        # Фирменный стиль первого ролика: крупная движущаяся типографика
        # проходит позади основного заголовка и создаёт глубину кадра.
        kinetic_text = "ИИ ВЕБ"
        kinetic_font = get_font(max(42, int(w*.29)), True)
        kinetic_box = d.textbbox((0, 0), kinetic_text, font=kinetic_font,
                                 stroke_width=max(1, w//500))
        kinetic_width = kinetic_box[2] - kinetic_box[0]
        travel = (w + kinetic_width + int(w*.35))
        phase = (t / max(.1, duration) * 1.65) % 1.0
        kinetic_x = int(-kinetic_width + phase * travel)
        kinetic_y = int(h*.405)
        d.text((kinetic_x+3, kinetic_y+5), kinetic_text, font=kinetic_font,
               fill=(0, 8, 24, 48), stroke_width=max(2, w//260),
               stroke_fill=(0, 8, 24, 28))
        d.text((kinetic_x, kinetic_y), kinetic_text, font=kinetic_font,
               fill=(105, 170, 255, 48), stroke_width=max(1, w//420),
               stroke_fill=(150, 210, 255, 82))

        fade = max(0, min(1, t/.45, (duration-t)/.45))
        if c["logo"] and os.path.isfile(c["logo"]):
            try:
                with Image.open(c["logo"]) as source:
                    logo = ImageOps.exif_transpose(source).convert("RGBA")
                logo.thumbnail((int(w*.38/1.5), int(h*.13/1.5)), Image.Resampling.LANCZOS)
                layer.alpha_composite(logo, (w-logo.width-margin, h-logo.height-margin))
            except Exception:
                pass
        else:
            # Компактный светящийся AI-знак, как верхний элемент первого ролика.
            badge_size = max(58, int(w*.145))
            bx = (w-badge_size)//2
            by = int(h*.065)
            d.rounded_rectangle((bx, by, bx+badge_size, by+badge_size),
                                radius=max(8, badge_size//7),
                                fill=(7, 22, 46, int(225*fade)),
                                outline=(105, 195, 255, int(220*fade)),
                                width=max(2, w//360))
            badge_font = get_font(int(badge_size*.43), True)
            badge_text = "AI"
            badge_box = d.textbbox((0,0), badge_text, font=badge_font)
            d.text((bx+(badge_size-(badge_box[2]-badge_box[0]))//2,
                    by+(badge_size-(badge_box[3]-badge_box[1]))//2-badge_box[1]),
                   badge_text, font=badge_font, fill=(240,248,255,int(255*fade)))
        maxw = int(w*.84)
        # Крупная типографика, чтобы текст читался на мобильном экране.
        title_size, sub_size, tag_size = int(w*.09), int(w*.052), int(w*.034)
        title, sub, tag = str(c["title"]).strip(), str(c["subtitle"]).strip(), str(c["tag"]).strip()
        tf = get_font(title_size, True)
        while title_size > 18 and max((d.textbbox((0,0),s,font=tf)[2] for s in wrap_text(d,title,tf,maxw)), default=0) > maxw:
            title_size -= 2
            tf = get_font(title_size, True)
        sf, bf = get_font(sub_size), get_font(tag_size, True)
        title_lines, sub_lines = wrap_text(d,title,tf,maxw), wrap_text(d,sub,sf,maxw)
        title_h, sub_h = int(tf.size*1.22)*len(title_lines), int(sf.size*1.4)*len(sub_lines)
        content_h = title_h + sub_h + int(h*.035)
        y = max(int(h*.27), min(int(h*.48), (h-content_h)//2))
        for line in title_lines:
            tw = d.textbbox((0,0),line,font=tf)[2]
            x = (w-tw)//2
            d.text((x+2,y+3),line,font=tf,fill=(0,0,0,int(180*fade)),
                   stroke_width=max(1,w//900),stroke_fill=(0,0,0,int(100*fade)))
            d.text((x,y),line,font=tf,fill=(255,255,255,int(255*fade)),
                   stroke_width=max(1,w//1200),stroke_fill=(25,60,100,int(130*fade)))
            y += int(tf.size*1.22)
        y += int(h*.025)
        for line in sub_lines:
            tw = d.textbbox((0,0),line,font=sf)[2]
            d.text(((w-tw)//2,y),line,font=sf,fill=(130,205,255,int(255*fade)))
            y += int(sf.size*1.4)
        if tag:
            while tag_size > 12 and d.textbbox((0,0),tag,font=bf)[2] > int(w*.78):
                tag_size -= 1
                bf = get_font(tag_size, True)
            tag_lines = wrap_text(d,tag,bf,int(w*.76))
            yy, line_h = int(h*.82), int(bf.size*1.35)
            box_h = line_h*len(tag_lines)+int(h*.025)
            widths = [d.textbbox((0,0),s,font=bf)[2] for s in tag_lines]
            box_w = min(int(w*.84),max(widths,default=0)+int(w*.07))
            x0 = (w-box_w)//2
            d.rounded_rectangle((x0,yy,x0+box_w,yy+box_h),radius=max(8,int(w*.018)),
                                fill=(8,25,48,int(205*fade)),outline=(100,180,255,int(170*fade)),
                                width=max(1,w//700))
            for i,line in enumerate(tag_lines):
                d.text(((w-widths[i])//2,yy+int(h*.012)+i*line_h),line,font=bf,
                       fill=(255,255,255,int(255*fade)))
        rendered = Image.alpha_composite(base.convert("RGBA"),layer).convert("RGB")
        if self.brand_logo is not None:
            rendered = overlay_brand_logo(rendered, self.brand_logo)
        return rendered

    def render(self):
        c, = (self.c,)
        w, h = c["size"]
        out = Path(c["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        temp = out.with_name(out.stem + "_rendering.mp4")
        cmd = [ff,"-y","-hide_banner","-loglevel","error","-f","rawvideo","-pix_fmt","rgb24",
               "-s",f"{w}x{h}","-r",str(c["fps"]),"-i","-","-an","-c:v","libx264",
               "-preset",c["preset"],"-crf",str(c["crf"]),"-pix_fmt","yuv420p",
               "-movflags","+faststart",str(temp)]
        process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE)
        total = int(c["duration"] * c["fps"])
        try:
            for n in range(total):
                process.stdin.write(self.frame(n/c["fps"]).tobytes())
                if n % max(1,c["fps"]//2) == 0:
                    self.progress(int(n*85/total))
            process.stdin.close()
            err = process.stderr.read().decode("utf-8","replace")
            code = process.wait()
            if code:
                raise RuntimeError("Ошибка кодирования видео: " + err[-2500:])
        except Exception:
            try: process.kill()
            except Exception: pass
            temp.unlink(missing_ok=True)
            raise
        if c["music"]:
            mux = out.with_name(out.stem + "_audio.mp4")
            acmd = [ff,"-y","-hide_banner","-loglevel","error","-i",str(temp),
                    "-stream_loop","-1","-i",c["music"],"-t",str(c["duration"]),
                    "-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac",
                    "-b:a","192k","-shortest","-movflags","+faststart",str(mux)]
            result = subprocess.run(acmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            if result.returncode:
                raise RuntimeError("Не удалось добавить музыку: " +
                                   result.stderr.decode("utf-8","replace")[-1800:])
            temp.unlink(missing_ok=True)
            shutil.move(str(mux),str(out))
        else:
            shutil.move(str(temp),str(out))
        self.progress(95)
        verify = subprocess.run([ff,"-v","error","-i",str(out),"-f","null","-"],
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        if verify.returncode:
            raise RuntimeError("Проверка MP4 не пройдена: " +
                               verify.stderr.decode("utf-8","replace")[-1500:])
        self.progress(100)
        return out

def save_upload(upload, folder, prefix):
    suffix = Path(upload.name).suffix.lower()
    target = Path(folder) / f"{prefix}_{time.time_ns()}{suffix}"
    target.write_bytes(upload.getbuffer())
    return str(target)

def save_media_bytes(data: bytes, filename: str, folder: str, prefix: str) -> str:
    """Save a selected media-library/Yandex image into the current video project."""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}:
        raise ValueError("Video Engine принимает изображения и GIF, но не видеоклипы.")
    target = Path(folder) / f"{prefix}_{time.time_ns()}{suffix}"
    target.write_bytes(data)
    return str(target)

def main():
    st.title("🎬 AI MEDIA PRO")
    st.subheader(f"VIDEO ENGINE LITE {APP_VERSION}")
    st.caption("Локальный motion design в браузере · без платных AI-генераций")
    st.info("Два режима: создание видео из фотографий и GIF или оформление готового видеоролика текстом, логотипом и музыкой. Поле описания — заметка к ролику, а не генерация новых AI-сцен.")
    if "workdir" not in st.session_state:
        st.session_state.workdir = tempfile.mkdtemp(prefix="aimediapro_video_")
    workdir = st.session_state.workdir

    mode = st.radio(
        "Режим работы",
        ["Создать видео из изображений", "Оформить готовое видео"],
        horizontal=True,
        key="video_engine_mode",
    )
    if mode == "Оформить готовое видео":
        render_video_overlay_mode(workdir)
        return

    st.header("1. Материалы")
    uploads = st.file_uploader("Добавить изображения и анимированные GIF", type=["png","jpg","jpeg","webp","bmp","tif","tiff","gif"], accept_multiple_files=True, key="images_upload")
    if "image_paths" not in st.session_state:
        st.session_state.image_paths = []
    if "loaded_image_signatures" not in st.session_state:
        st.session_state.loaded_image_signatures = set()

    # Direct read-only connection to the same Yandex Disk bridge used by the
    # central media library. Files are copied into this video project only;
    # originals on Yandex Disk are never modified.
    with st.expander("☁️ Выбрать изображения и скриншоты с Яндекс Диска", expanded=False):
        try:
            yandex_api_key = str(st.secrets.get("YANDEX_DISK_BRIDGE_API_KEY", "")).strip()
            yandex_bridge_url = str(
                st.secrets.get("YANDEX_DISK_BRIDGE_URL", DEFAULT_BRIDGE_URL)
            ).strip()
        except Exception:
            yandex_api_key = ""
            yandex_bridge_url = DEFAULT_BRIDGE_URL

        if not yandex_api_key:
            st.info(
                "Для прямого доступа добавьте YANDEX_DISK_BRIDGE_API_KEY "
                "в Streamlit Secrets. Ключ не нужно вставлять в код."
            )
        else:
            if "video_yandex_disk_path" not in st.session_state:
                st.session_state.video_yandex_disk_path = ""
            current_remote_path = st.session_state.video_yandex_disk_path

            nav_left, nav_home, nav_up, nav_refresh = st.columns([5, 1, 1, 1])
            with nav_left:
                st.caption(
                    "Яндекс Диск / Скрины"
                    + ("/" + current_remote_path if current_remote_path else "")
                )
            with nav_home:
                if st.button("Корень", key="video_yandex_home"):
                    st.session_state.video_yandex_disk_path = ""
                    st.rerun()
            with nav_up:
                if st.button(
                    "Вверх",
                    key="video_yandex_up",
                    disabled=not current_remote_path,
                ):
                    st.session_state.video_yandex_disk_path = "/".join(
                        current_remote_path.split("/")[:-1]
                    )
                    st.rerun()
            with nav_refresh:
                refresh_remote = st.button("Обновить", key="video_yandex_refresh")

            listing_key = "video_yandex_listing"
            cached_remote_path = st.session_state.get("video_yandex_listing_path")
            if (
                refresh_remote
                or cached_remote_path != current_remote_path
                or st.session_state.get(listing_key) is None
            ):
                try:
                    with st.spinner("Читаем папку на Яндекс Диске..."):
                        st.session_state[listing_key] = list_yandex_disk_files(
                            api_key=yandex_api_key,
                            bridge_url=yandex_bridge_url,
                            path=current_remote_path,
                            offset=0,
                            limit=100,
                        )
                    st.session_state.video_yandex_listing_path = current_remote_path
                    st.session_state.video_yandex_listing_error = ""
                except Exception as exc:
                    st.session_state[listing_key] = None
                    st.session_state.video_yandex_listing_error = str(exc)

            browser_result = st.session_state.get(listing_key)
            if browser_result is None:
                st.error(
                    "Не удалось открыть Яндекс Диск: "
                    + st.session_state.get("video_yandex_listing_error", "неизвестная ошибка")
                )
            else:
                folders = browser_result.get("folders", [])
                if folders:
                    folder_names = [item["name"] for item in folders]
                    chosen_folder = st.selectbox(
                        "Подпапка",
                        ["—"] + folder_names,
                        key=f"video_yandex_folder_{current_remote_path or 'root'}",
                    )
                    if st.button(
                        "Открыть выбранную папку",
                        key=f"video_yandex_open_folder_{current_remote_path or 'root'}",
                        disabled=chosen_folder == "—",
                    ):
                        target_folder = next(
                            item["path"] for item in folders
                            if item["name"] == chosen_folder
                        )
                        st.session_state.video_yandex_disk_path = target_folder
                        st.session_state[listing_key] = None
                        st.rerun()

                image_files = [
                    item for item in browser_result.get("files", [])
                    if item.get("type") in {
                        "image/png", "image/jpeg", "image/webp", "image/gif"
                    }
                ]
                if image_files:
                    remote_labels = {
                        f"{item['name']} · {int(item.get('size') or 0) / 1024:.1f} КБ": item["path"]
                        for item in image_files
                    }
                    selected_remote_labels = st.multiselect(
                        "Выберите материалы для текущего видеопроекта",
                        list(remote_labels),
                        key=f"video_yandex_files_{current_remote_path or 'root'}",
                    )
                    if st.button(
                        "Добавить выбранные материалы в видеостудию",
                        type="primary",
                        key=f"video_yandex_import_{current_remote_path or 'root'}",
                        disabled=not selected_remote_labels,
                    ):
                        added = 0
                        skipped = 0
                        for selected_label in selected_remote_labels:
                            remote_file_path = remote_labels[selected_label]
                            try:
                                with st.spinner(f"Загружаем {Path(remote_file_path).name}..."):
                                    file_bytes, metadata = get_file_from_yandex_disk(
                                        remote_file_path,
                                        api_key=yandex_api_key,
                                        bridge_url=yandex_bridge_url,
                                    )
                                if metadata["content_type"] not in {
                                    "image/png", "image/jpeg", "image/webp", "image/gif"
                                }:
                                    raise ValueError("Поддерживаются только изображения и GIF.")
                                signature = hashlib.sha256(file_bytes).hexdigest()
                                if signature in st.session_state.loaded_image_signatures:
                                    skipped += 1
                                    continue
                                with Image.open(__import__("io").BytesIO(file_bytes)) as image:
                                    image.verify()
                                saved_path = save_media_bytes(
                                    file_bytes, metadata["filename"], workdir, "yandex"
                                )
                                st.session_state.image_paths.append(saved_path)
                                st.session_state.loaded_image_signatures.add(signature)
                                added += 1
                            except Exception as exc:
                                st.warning(f"{Path(remote_file_path).name}: {exc}")
                        if added or skipped:
                            st.success(
                                f"Добавлено в проект: {added}. Уже были в проекте: {skipped}. "
                                "Оригиналы на Яндекс Диске не изменены."
                            )
                else:
                    st.caption("В этой папке нет изображений PNG, JPG, WEBP или GIF.")
                st.caption(
                    "Видеостудия сейчас монтирует фотографии и GIF. "
                    "Видеоклипы MP4/MOV/AVI можно хранить на Диске, но они пока не являются входными сценами этого движка."
                )

    if uploads:
        for item in uploads:
            signature = hashlib.sha256(item.getbuffer()).hexdigest()
            if signature not in st.session_state.loaded_image_signatures:
                try:
                    with Image.open(item) as im:
                        im.verify()
                    st.session_state.image_paths.append(save_upload(item, workdir, "image"))
                    st.session_state.loaded_image_signatures.add(signature)
                except Exception as exc:
                    st.warning(f"{item.name}: файл пропущен — {exc}")
    paths = st.session_state.image_paths
    if paths:
        st.write(f"Материалов в проекте (фото и GIF): **{len(paths)}**")
        for idx, path in enumerate(paths):
            cols = st.columns([6,1,1,1])
            cols[0].write(f"{idx+1}. {Path(path).name}")
            if cols[1].button("↑", key=f"up_{idx}", disabled=idx == 0):
                paths[idx-1], paths[idx] = paths[idx], paths[idx-1]
                st.rerun()
            if cols[2].button("↓", key=f"down_{idx}", disabled=idx == len(paths)-1):
                paths[idx+1], paths[idx] = paths[idx], paths[idx+1]
                st.rerun()
            if cols[3].button("Удалить", key=f"del_{idx}"):
                paths.pop(idx)
                st.rerun()
        if st.button("Очистить список изображений"):
            st.session_state.image_paths = []
            st.rerun()
    else:
        st.caption("Пока нет материалов — можно загрузить фотографии и GIF. Анимация GIF будет воспроизводиться в готовом MP4.")

    c1,c2 = st.columns(2)
    with c1:
        logo_upload = st.file_uploader("Логотип (необязательно)", type=["png","jpg","jpeg","webp"], key="logo_upload")
        if logo_upload:
            signature = (logo_upload.name, logo_upload.size)
            if st.session_state.get("logo_signature") != signature:
                st.session_state.logo_path = save_upload(logo_upload,workdir,"logo")
                st.session_state.logo_signature = signature
        logo_path = st.session_state.get("logo_path","")
        if logo_path:
            st.caption("Логотип загружен: " + Path(logo_path).name)
    with c2:
        music_upload = st.file_uploader("Музыка (необязательно)", type=["mp3","wav","m4a","aac","ogg","flac"], key="music_upload")
        if music_upload:
            signature = (music_upload.name, music_upload.size)
            if st.session_state.get("music_signature") != signature:
                st.session_state.music_path = save_upload(music_upload,workdir,"music")
                st.session_state.music_signature = signature
        music_path = st.session_state.get("music_path","")
        if music_path:
            st.caption("Аудио загружено: " + Path(music_path).name)

    brand_watermark_video = st.checkbox(
        "Добавить эмблему «Уверен и Готов» в правый нижний угол видео",
        value=False,
        key="brand_watermark_video"
    )
    st.caption("Эмблема будет видна на протяжении всего ролика. Загрузка отдельного логотипа выше остаётся независимой.")

    st.header("2. Задача и текст ролика")
    brief = st.text_area("Описание замысла / сценарий", height=110,
                         placeholder="Вставьте или напишите сценарий. Ctrl+V, Ctrl+C, Ctrl+X и контекстное меню браузера работают стандартно.")
    title = st.text_input("Заголовок", "AI MEDIA PRO")
    subtitle = st.text_input("Подзаголовок", "Создавай • Генерируй • Продвигай")
    tag = st.text_input("Нижняя плашка", "ТВОЯ AI-СТУДИЯ ДЛЯ КРЕАТИВА И РОСТА")

    with st.expander("✨ Подготовить видеозадание для Canva AI", expanded=False):
        st.caption(
            "Этот блок готовит сценарное ТЗ для генерации через Canva MCP в ChatGPT. "
            "Он не запускает платную генерацию и не подключается к Canva напрямую из Streamlit."
        )
        canva_left, canva_right = st.columns(2)
        with canva_left:
            canva_ratio = st.selectbox("Формат для Canva", ["9:16", "16:9"], index=0, key="canva_ratio")
            canva_duration = st.slider("Длительность AI-клипа, секунд", 5, 30, 15, key="canva_duration")
        with canva_right:
            canva_platform = st.selectbox(
                "Площадка публикации",
                ["YouTube Shorts / Reels / TikTok", "YouTube", "VK Клипы", "Универсальный ролик"],
                key="canva_platform",
            )
            canva_style = st.text_input(
                "Визуальный стиль",
                "Реалистичный технологичный рекламный ролик, фирменная сине-фиолетовая палитра",
                key="canva_style",
            )
        canva_cta = st.text_input("Призыв к действию", "Узнайте больше", key="canva_cta")
        canva_rules = st.text_area(
            "Что обязательно сохранить / чего избегать",
            "Не выдумывать факты, цены, отзывы и характеристики. Не искажать логотипы и реальные объекты. "
            "Не добавлять нечитаемый текст в кадр — текст и титры можно наложить при финальном монтаже.",
            height=85,
            key="canva_rules",
        )
        if st.button("СФОРМИРОВАТЬ ТЗ ДЛЯ CANVA AI", key="make_canva_brief"):
            brief_lines = [
                "Создай короткий AI-видеоролик для проекта AI MEDIA PRO.",
                f"Основная идея: {brief.strip() or title.strip() or 'Технологичный промо-ролик'}",
                f"Заголовок / тема: {title.strip() or 'AI MEDIA PRO'}",
                f"Подзаголовок: {subtitle.strip()}",
                f"Формат кадра: {canva_ratio}. Площадка: {canva_platform}.",
                f"Длительность: {canva_duration} секунд.",
                f"Визуальное направление: {canva_style.strip()}",
                f"Призыв к действию: {canva_cta.strip() or 'Без призыва к действию'}",
                f"Ограничения: {canva_rules.strip()}",
                "",
                "Подготовь связную раскадровку с конкретными действиями в каждом кадре, "
                "логичными переходами, единым визуальным стилем и последовательностью событий.",
                "Не заявляй о реальных свойствах или результатах, которых нет в исходном описании.",
                "Сгенерируй видео через подключённый Canva AI инструмент в ChatGPT. "
                "Перед запуском покажи обязательное предупреждение о расходе AI-лимита и дождись подтверждения.",
                "После генерации сохрани ролик в Canva Projects; затем его можно экспортировать в MP4 "
                "и передать в медиатеку AI MEDIA PRO.",
            ]
            st.session_state["canva_brief_text"] = "\n".join(brief_lines)
        if st.session_state.get("canva_brief_text"):
            st.text_area("Готовое ТЗ — можно скопировать и вставить в ChatGPT", key="canva_brief_text", height=260)
            st.download_button(
                "Скачать ТЗ для Canva AI (.txt)",
                data=st.session_state["canva_brief_text"].encode("utf-8"),
                file_name="AI_MEDIA_PRO_Canva_AI_video_brief.txt",
                mime="text/plain",
                key="download_canva_brief",
            )

    st.header("3. Формат, качество и экспорт")
    left,right = st.columns(2)
    with left:
        fmt = st.selectbox("Формат",list(FORMATS),index=1)
        duration = st.select_slider("Длительность, секунд",options=[6,8,10,12,15,20,30,45,60],value=10)
        fps = st.selectbox("FPS",[24,25,30],index=0)
    with right:
        quality_label = st.selectbox("Качество",["Экономное (CRF 27)","Стандарт (CRF 23)","Высокое (CRF 19)"],index=1)
        transition = st.selectbox("Переход между фото, секунд",[0.0,0.3,0.5,0.7],index=2)
        output_name = st.text_input("Имя MP4-файла","AI_MEDIA_PRO_promo.mp4")
    size = FORMATS[fmt]
    if "4K" in fmt:
        st.warning("4K требует значительно больше памяти и времени. На бесплатном облачном тарифе возможна нехватка ресурсов. Это экспортный размер, а не AI-улучшение исходников.")
    if size[0]*size[1] >= 3840*2160:
        st.caption("Совет: сначала проверьте ролик в Full HD, затем запускайте 4K.")
    st.caption("Справка: 9:16 Full HD · 24 FPS · CRF 23 — стандартный вариант для вертикальных публикаций.")
    preview_col, render_col = st.columns(2)
    if preview_col.button("Предпросмотр первого кадра"):
        try:
            cfg = {"images":paths,"logo":st.session_state.get("logo_path",""),"music":st.session_state.get("music_path",""),
                   "title":title,"subtitle":subtitle,"tag":tag,"duration":duration,"size":size,
                   "fps":fps,"output":str(Path(workdir)/"preview.mp4"),"transition":transition,
                   "brand_watermark":brand_watermark_video,
                   "crf":23,"preset":"ultrafast"}
            image = VideoRenderer(cfg).frame(0)
            image.thumbnail((480,600),Image.Resampling.LANCZOS)
            st.image(image,caption="Первый кадр")
        except Exception as exc:
            st.error(f"Предпросмотр не удался: {exc}")

    if render_col.button("СОБРАТЬ РОЛИК",type="primary",use_container_width=True):
        if not title.strip() and not subtitle.strip():
            st.error("Укажите заголовок или подзаголовок.")
            st.stop()
        if len(paths)>80:
            st.error("Для одной сборки используйте не более 80 изображений.")
            st.stop()
        safe_name = Path(output_name.strip() or "AI_MEDIA_PRO_promo.mp4").name
        if not safe_name.lower().endswith(".mp4"):
            safe_name += ".mp4"
        output = str(Path(workdir)/safe_name)
        cfg = {"images":paths[:],"logo":st.session_state.get("logo_path",""),
               "music":st.session_state.get("music_path",""),"title":title,"subtitle":subtitle,
               "tag":tag,"brief":brief,"duration":int(duration),"size":size,"fps":int(fps),
               "output":output,"transition":float(transition),
               "brand_watermark":brand_watermark_video,
               "crf":int(quality_label.split()[-1].strip(")")),"preset":"ultrafast"}
        progress = st.progress(0)
        status = st.empty()
        try:
            status.info("Подготовка кадров и запуск FFmpeg…")
            def update(value):
                percent = min(100, max(0, int(value)))
                progress.progress(percent, text=f"Сборка MP4… {percent}%")
                status.info(f"Сборка MP4… {percent}%")
            result = VideoRenderer(cfg,update).render()
            status.success("Готово: MP4 создан и проверен декодированием FFmpeg.")
            st.video(str(result))
            st.download_button("Скачать готовый MP4",data=result.read_bytes(),
                               file_name=safe_name,mime="video/mp4",type="primary")
            st.caption(f"Размер файла: {result.stat().st_size/1024/1024:.2f} МБ")
            st.session_state.last_output = str(result)
        except Exception as exc:
            status.error("Ошибка экспорта.")
            st.exception(exc)
            st.code(traceback.format_exc())
    st.divider()
    st.markdown('<p class="small-note">Важно: файлы в бесплатном облачном окружении не являются постоянным хранилищем. Сразу скачивайте готовый MP4 и храните исходники у себя или в медиатеке.</p>',unsafe_allow_html=True)
    st.caption("AI MEDIA PRO · Video Engine Lite · без платных API и без автоматической публикации")

if __name__ == "__main__":
    main()
