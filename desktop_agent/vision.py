"""Visual fallback: OpenCV template matching + Tesseract OCR. Coordinate clicks only as a last resort,
and only on a match found in the live screen."""
import base64, io
import numpy as np

def _cv(): 
    import cv2; return cv2

def _tess():
    import os, shutil, sys, pytesseract
    if not shutil.which("tesseract") and sys.platform == "win32":
        for p in (r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe", r"%ProgramFiles%\Tesseract-OCR\tesseract.exe", r"%ProgramFiles(x86)%\Tesseract-OCR\tesseract.exe"):
            p = os.path.expandvars(p)
            if os.path.isfile(p): pytesseract.pytesseract.tesseract_cmd = p; break
    return pytesseract
def decode_image(b64: str):
    cv2 = _cv(); return cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)

def find_template(screen_bgr, template_bgr, threshold=0.9):
    """Returns (cx, cy, score) of the best match, or None if below threshold."""
    cv2 = _cv()
    if float(template_bgr.std()) < 2.0: return None     # featureless template: normalized matching is undefined, never click on it
    if template_bgr.shape[0] > screen_bgr.shape[0] or template_bgr.shape[1] > screen_bgr.shape[1]: return None
    res = cv2.matchTemplate(screen_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if score < threshold: return None
    h, w = template_bgr.shape[:2]; return (loc[0] + w // 2, loc[1] + h // 2, float(score))

def ocr_find_text(screen_bgr, text, lang="eng+ara"):
    """Locate text on screen via OCR; returns center of the first matching word box or None."""
    pytesseract = _tess()
    cv2 = _cv(); rgb = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2RGB)
    d = pytesseract.image_to_data(rgb, lang=lang, output_type=pytesseract.Output.DICT)
    want = text.strip().lower()
    for i, w in enumerate(d["text"]):
        if w and w.strip().lower() == want and float(d["conf"][i]) > 40:
            return (d["left"][i] + d["width"][i] // 2, d["top"][i] + d["height"][i] // 2)
    return None

def ocr_text(screen_bgr, lang="eng+ara"):
    pytesseract = _tess(); cv2 = _cv(); return pytesseract.image_to_string(cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2RGB), lang=lang)
