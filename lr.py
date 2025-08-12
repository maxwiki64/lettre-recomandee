# lr.py
# ------------------------------------------------------------
# Génère une lettre PDF (1 page) avec :
# - logo en haut à droite
# - coordonnées émetteur à gauche
# - coordonnées client + date alignées à droite
# - texte sans la ligne "Publipostage ANNULATION - ..."
#
# Lancement : streamlit run lr.py
# ------------------------------------------------------------
import io
import os
import re
from datetime import datetime, date
from zoneinfo import ZoneInfo

import streamlit as st
import pdfplumber
from PIL import Image, UnidentifiedImageError

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader

# ---------------------------
# Dates FR
# ---------------------------
MONTHS_FR = [
    "janvier","février","mars","avril","mai","juin",
    "juillet","août","septembre","octobre","novembre","décembre"
]
MONTH_INDEX = {m: i+1 for i, m in enumerate(MONTHS_FR)}

def today_fr(tz="Europe/Paris") -> str:
    d = datetime.now(ZoneInfo(tz)).date()
    return f"{d.day} {MONTHS_FR[d.month-1]} {d.year}"

def format_date_fr(d: date) -> str:
    return f"{d.day} {MONTHS_FR[d.month-1]} {d.year}"

_re_ddmmyyyy = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_re_longfr = re.compile(
    r"(\d{1,2})\s+(janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre)\s+(\d{4})",
    re.IGNORECASE,
)

def parse_date_any(s: str) -> date | None:
    s = s.strip()
    if m := _re_ddmmyyyy.search(s):
        d, mth, y = map(int, m.groups())
        return date(y, mth, d)
    if m := _re_longfr.search(s):
        d = int(m.group(1))
        month = MONTH_INDEX[m.group(2).lower()]
        y = int(m.group(3))
        return date(y, month, d)
    return None

def euros_clean(s: str) -> str:
    t = s.replace("\xa0"," ").replace("€","").replace(" ", "")
    t = t.replace(",", ".")
    try:
        v = float(t)
        if v.is_integer():
            return str(int(v))
        return f"{v:.2f}".rstrip("0").rstrip(".")
    except Exception:
        return s

# ---------------------------
# Parsing facture
# ---------------------------
FACTURE_NO_RE = re.compile(r"N[°º]\s*de\s*facture\s*:\s*([A-Z0-9\-]+)")
FACTURE_DATE_RE = re.compile(r"Date\s+de\s+facturation\s*:\s*([\w\s/]+)")
ECHEANCE_RE = re.compile(r"Date\s+limite\s+de\s+paiement\s*:\s*([\w\s/]+)")
MONTANT_RE = re.compile(r"Montant\s+à\s+payer\s*([0-9][0-9\s\.,]*)")
CLIENT_BLOCK_RE = re.compile(r"Client\s+([\s\S]*?)(?:Email\s*:\s*([^\s]+))", re.IGNORECASE)

@st.cache_data(show_spinner=False)
def extract_text_from_pdf(file_bytes: bytes) -> str:
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        return "\n".join([(p.extract_text() or "") for p in pdf.pages])

def parse_invoice(text: str) -> dict:
    d = {
        "emit_addr1": "Technopole Izarbel",
        "emit_addr2": "29 allée Grace Hopper",
        "emit_zipcity": "64210 BIDART",
        "emit_email": "contact@wikicampers.fr",
        "emit_phone": "09 83 02 20 88",
        "city": "Bidart",
        "today": today_fr(),
        "facture_no": "",
        "facture_date": "",
        "montant": "",
        "client_name": "",
        "client_addr1": "",
        "client_addr2": "",
        "client_zipcity": "",
        "client_email": "",
        "relance_date": "",
    }

    if m := FACTURE_NO_RE.search(text):
        d["facture_no"] = m.group(1).strip()

    if m := FACTURE_DATE_RE.search(text):
        dd = parse_date_any(m.group(1))
        d["facture_date"] = dd.strftime("%d/%m/%Y") if dd else m.group(1).strip()

    if m := MONTANT_RE.search(text):
        d["montant"] = euros_clean(m.group(1))

    if m := CLIENT_BLOCK_RE.search(text):
        block = m.group(1)
        email = (m.group(2) or "").strip()
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if lines:
            d["client_name"] = lines[0]
        if len(lines) >= 2:
            d["client_addr1"] = lines[1]
        if len(lines) >= 3:
            if re.search(r"\b\d{5}\b", lines[-1]):
                d["client_zipcity"] = lines[-1]
                if len(lines) >= 3 and lines[2] != lines[-1]:
                    d["client_addr2"] = lines[2]
        d["client_email"] = email

    return d

# ---------------------------
# Corps de la lettre (sans les blocs adresses / date)
# ---------------------------
def build_body_text(ctx: dict) -> str:
    sujet = (
        "Objet : Mise en demeure — Facture impayée \n"
        f"Pièce jointe : Duplicata de facture n° : {ctx['facture_no']} \n\n"
    )

    p1 = (
        "Madame, Monsieur,  \n  \n"
        f"Sauf erreur ou omission de notre part, le paiement de la facture n° : {ctx['facture_no']} \n"
        f"datée du {ctx['facture_date']}, pour un montant de {ctx['montant']} euros, est arrivé à échéance. \n"
        "Nous vous adressons, à toutes fins utiles, un duplicata de la facture en pièce jointe.  \n"
    )

    p2_relance = ""
    if ctx.get("facture_date"):
        p2_relance = f"Pour rappel, nous vous avons envoyé ladite facture par email le {ctx['facture_date']}.  \n"
    if ctx.get("relance_date"):
        p2_relance += f"Nous vous avons ensuite relancé par mail le {ctx['relance_date']}. \n"

    p3 = (
        "\nEn dépit de nos précédentes relances, nous constatons qu'à la date de ce courrier, vous restez \n"
        f"redevable de la somme de {ctx['montant']} €. \n"
    )

    p4 = (
        "\nDans ces conditions, nous vous prions de bien vouloir considérer la présente comme une mise en \n"
        "demeure de nous régler ladite somme sous 10 jours.  \n"
    )

    p5 = (
        "\nDans le but de vous éviter des poursuites de recouvrement, nous vous informons de notre \n"
        "consentement à bien vouloir étudier toute résolution de cette mise en demeure par un accord à \n"
        "l’amiable ou une négociation. Cet effort de notre part constitue notre dernière proposition avant le \n"
        "passage de votre dossier en contentieux. Nous vous invitons donc à agir en conséquence. \n"
    )

    p6 = (
        "\nDans l’attente de votre retour, \n"
        "Nous vous prions d'agréer, Madame, Monsieur, l'expression de nos salutations distinguées.  \n"
        "\n \n \n"
        "Service comptabilité \n"
        "Wikicampers \n"
    )

    return sujet + p1 + "\n" + p2_relance + "\n" + p3 + "\n" + p4 + "\n" + p5 + "\n" + p6

# ---------------------------
# PDF (1 page, autosize)
# ---------------------------
def register_font():
    font_name = "Helvetica"
    try:
        if os.path.exists("DejaVuSans.ttf"):
            pdfmetrics.registerFont(TTFont("DejaVuSans", "DejaVuSans.ttf"))
            font_name = "DejaVuSans"
        elif os.path.exists("LiberationSans-Regular.ttf"):
            pdfmetrics.registerFont(TTFont("LiberationSans", "LiberationSans-Regular.ttf"))
            font_name = "LiberationSans"
    except Exception:
        font_name = "Helvetica"
    return font_name

def wrap_text(text, font_name, font_size, max_width_pt):
    out = []
    for raw in text.split("\n"):
        words = raw.split(" ")
        if not words:
            out.append("")
            continue
        cur = ""
        for w in words:
            test = (cur + " " + w).strip() if cur else w
            if pdfmetrics.stringWidth(test, font_name, font_size) <= max_width_pt:
                cur = test
            else:
                if cur:
                    out.append(cur)
                # casse un mot trop long
                if pdfmetrics.stringWidth(w, font_name, font_size) > max_width_pt:
                    chunk = ""
                    for ch in w:
                        if pdfmetrics.stringWidth(chunk + ch, font_name, font_size) <= max_width_pt:
                            chunk += ch
                        else:
                            out.append(chunk)
                            chunk = ch
                    cur = chunk
                else:
                    cur = w
        out.append(cur)
    return out

def _safe_image_reader(logo_bytes: bytes):
    """
    Tente plusieurs méthodes pour lire l'image du logo (robuste).
    """
    try:
        # 1) Lecture PIL -> ImageReader
        img = Image.open(io.BytesIO(logo_bytes))
        # Si l'image a un alpha, ok ; sinon convert('RGBA') pas nécessaire
        return ImageReader(img)
    except UnidentifiedImageError:
        pass
    except Exception:
        pass
    try:
        # 2) Directement via le flux binaire
        return ImageReader(io.BytesIO(logo_bytes))
    except Exception:
        return None

def render_pdf(ctx: dict, body_text: str, logo_bytes: bytes | None) -> bytes:
    PAGE_W, PAGE_H = A4
    M_LEFT = 20 * mm
    M_RIGHT = 20 * mm
    M_TOP = 18 * mm
    M_BOTTOM = 18 * mm

    font_name = register_font()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)

    # Logo (optionnel) en haut à droite
    header_h = 0
    if logo_bytes:
        ir = _safe_image_reader(logo_bytes)
        if ir:
            try:
                max_w, max_h = 120, 60  # points
                iw, ih = ir.getSize()
                ratio = min(max_w / iw, max_h / ih)
                dw, dh = iw * ratio, ih * ratio
                x = PAGE_W - M_RIGHT - dw
                y = PAGE_H - M_TOP - dh
                c.drawImage(ir, x, y, width=dw, height=dh, mask='auto')
                header_h = dh + 8
            except Exception:
                header_h = 0

    usable_w = PAGE_W - M_LEFT - M_RIGHT

    # Styles
    body_font_size = 11.5
    min_font = 9.0
    leading_factor = 1.25
    leading = body_font_size * leading_factor

    # Coordonnées (en-tête) : émetteur à gauche, client à droite, date à droite
    c.setFont(font_name, 10.5)
    top_y = PAGE_H - M_TOP - header_h

    # Bloc émetteur (gauche)
    em_lines = [
        ctx["emit_addr1"],
        ctx["emit_addr2"],
        ctx["emit_zipcity"],
        "",
        ctx["emit_email"],
        ctx["emit_phone"],
    ]
    y = top_y
    for line in em_lines:
        y -= 12.5  # leading dédié pour les coordonnées
        c.drawString(M_LEFT, y, line)

    # Bloc client (droite)
    cl_lines = [
        ctx["client_name"],
        ctx["client_addr1"],
        ctx["client_addr2"],
        ctx["client_zipcity"],
        f"mail : {ctx['client_email']}" if ctx["client_email"] else "",
    ]
    # On calcule la plus grande largeur de ligne pour bien fixer y de départ, mais on aligne à droite avec drawRightString
    right_x = PAGE_W - M_RIGHT
    y_client = top_y
    for line in cl_lines:
        if line is None or line.strip() == "":
            continue
        y_client -= 12.5
        c.drawRightString(right_x, y_client, line)

    # Date (à droite, sous le bloc client)
    if ctx["city"] or ctx["today"]:
        y_client -= 20
        c.drawRightString(right_x, y_client, f"{ctx['city']}, le {ctx['today']}")

    # Corps du texte (sujet + paragraphes) sous les en-têtes
    # On positionne le départ du corps légèrement sous le plus bas des deux blocs
    start_y_body = min(y, y_client) - 18

    # Autosize pour tenir sur 1 page
    while True:
        lines = wrap_text(body_text, font_name, body_font_size, usable_w)
        leading = body_font_size * leading_factor
        # Estimation de la hauteur totale nécessaire
        total_h = len(lines) * leading
        if (start_y_body - total_h) >= M_BOTTOM or body_font_size <= min_font:
            break
        body_font_size -= 0.5

    c.setFont(font_name, body_font_size)
    leading = body_font_size * leading_factor

    x = M_LEFT
    y_text = start_y_body
    for line in lines:
        y_text -= leading
        if y_text < M_BOTTOM:
            break  # sécurité
        c.drawString(x, y_text, line)

    c.showPage()
    c.save()
    pdf = buf.getvalue()
    buf.close()
    return pdf

# ---------------------------
# UI Streamlit
# ---------------------------
st.set_page_config(page_title="Lettre recommandée PDF (1 page)", page_icon="📬")
st.title("📬 Lettre recommandée — PDF (1 page)")

st.write("Dépose la **facture PDF**. Les champs sont remplis automatiquement. Le client est aligné à droite, plus de ligne d’en-tête superflue.")

uploaded = st.file_uploader("Facture (PDF)", type=["pdf"])

# Logo automatique : cherche 'logo.png' à côté du script, sinon upload optionnel
logo_default = b""
if os.path.exists("logo.png"):
    with open("logo.png", "rb") as f:
        logo_default = f.read()
logo_up = st.file_uploader("Logo (PNG/JPG) — facultatif si 'logo.png' présent", type=["png","jpg","jpeg"])
logo_bytes = logo_up.read() if logo_up is not None else (logo_default if logo_default else None)

parsed = {}
if uploaded is not None:
    text = extract_text_from_pdf(uploaded.getvalue())
    parsed = parse_invoice(text)

st.subheader("Champs")
col1, col2 = st.columns(2)
with col1:
    emit_addr1 = st.text_input("Adresse émetteur - ligne 1", value=parsed.get("emit_addr1","Technopole Izarbel"))
    emit_addr2 = st.text_input("Adresse émetteur - ligne 2", value=parsed.get("emit_addr2","29 allée Grace Hopper"))
    emit_zipcity = st.text_input("Adresse émetteur - CP+Ville", value=parsed.get("emit_zipcity","64210 BIDART"))
    emit_email = st.text_input("Email émetteur", value=parsed.get("emit_email","contact@wikicampers.fr"))
    emit_phone = st.text_input("Téléphone émetteur", value=parsed.get("emit_phone","09 83 02 20 88"))
with col2:
    client_name = st.text_input("Client — Nom", value=parsed.get("client_name",""))
    client_addr1 = st.text_input("Client — Adresse 1", value=parsed.get("client_addr1",""))
    client_addr2 = st.text_input("Client — Adresse 2", value=parsed.get("client_addr2",""))
    client_zipcity = st.text_input("Client — CP+Ville", value=parsed.get("client_zipcity",""))
    client_email = st.text_input("Client — Email", value=parsed.get("client_email",""))

col3, col4 = st.columns(2)
with col3:
    facture_no = st.text_input("N° de facture", value=parsed.get("facture_no",""))
    facture_date = st.text_input("Date de facturation (ex: 23/06/2025)", value=parsed.get("facture_date",""))
    relance_date = st.text_input("Date de relance (optionnel)", value=parsed.get("relance_date",""))
with col4:
    city = st.text_input("Ville d’émission", value=parsed.get("city","Bidart"))
    today = st.text_input("Date du courrier", value=parsed.get("today", today_fr()))
    montant = st.text_input("Montant (€)", value=parsed.get("montant",""))

ctx = {
    "emit_addr1": emit_addr1,
    "emit_addr2": emit_addr2,
    "emit_zipcity": emit_zipcity,
    "emit_email": emit_email,
    "emit_phone": emit_phone,
    "client_name": client_name,
    "client_addr1": client_addr1,
    "client_addr2": client_addr2,
    "client_zipcity": client_zipcity,
    "client_email": client_email,
    "city": city,
    "today": today,
    "facture_no": facture_no,
    "facture_date": facture_date,
    "montant": montant,
    "relance_date": relance_date,
}

body_text = build_body_text(ctx)

st.subheader("Aperçu du texte (hors adresses / date)")
st.text(body_text)

# Nettoie le nom du client pour enlever les espaces et caractères spéciaux
safe_client_name = ctx["client_name"].replace(" ", "_").replace("/", "_")
filename = f"LR_{safe_client_name}.pdf"

if st.button("📄 Générer le PDF (1 page)"):
    pdf_bytes = render_pdf(ctx, body_text, logo_bytes)
    st.download_button("⬇️ Télécharger le PDF", data=pdf_bytes, file_name=filename, mime="application/pdf")
