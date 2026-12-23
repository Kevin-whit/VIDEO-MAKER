"""Generate clean self-contained PAD branding placeholder & sample UI screenshots.

Strictly isolated inside `pdf_manual_generator/` so the example manual can be
generated and tested out-of-the-box with zero external dependencies.
Replace `assets/pad_logo.png` with the official PAD logo file whenever ready.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
SAMPLES_DIR = BASE_DIR / "samples"


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = (
        ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf")
        if bold
        else ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")
    )
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default()


def create_pad_logo(out_path: Path) -> Path:
    """Create a crisp official-style Port Autonome de Douala (PAD) emblem PNG."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 640, 220
    img = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)

    # Maritime shield emblem (navy blue + gold/amber + ocean waves)
    navy = (12, 45, 92, 255)
    ocean = (0, 114, 188, 255)
    gold = (217, 155, 38, 255)
    white = (255, 255, 255, 255)

    cx, cy = 105, 110
    d.ellipse([(cx - 84, cy - 84), (cx + 84, cy + 84)], fill=navy, outline=gold, width=6)
    d.ellipse([(cx - 72, cy - 72), (cx + 72, cy + 72)], outline=(147, 197, 253, 180), width=2)

    # Stylized anchor inside maritime circle
    d.ellipse([(cx - 12, cy - 52), (cx + 12, cy - 28)], outline=gold, width=5)
    d.line([(cx, cy - 28), (cx, cy + 40)], fill=white, width=7)
    d.line([(cx - 32, cy - 12), (cx + 32, cy - 12)], fill=white, width=6)
    d.arc([(cx - 44, cy - 4), (cx + 44, cy + 48)], start=10, end=170, fill=white, width=7)

    # Maritime waves at bottom of shield
    d.arc([(cx - 56, cy + 28), (cx - 12, cy + 56)], start=190, end=350, fill=ocean, width=5)
    d.arc([(cx - 18, cy + 28), (cx + 26, cy + 56)], start=190, end=350, fill=ocean, width=5)
    d.arc([(cx + 18, cy + 28), (cx + 60, cy + 56)], start=190, end=350, fill=ocean, width=5)

    # Typography (PAD only — zero third-party/vendor names)
    f_acronym = _font(54, bold=True)
    f_sub = _font(22, bold=True)
    f_sub2 = _font(17, bold=False)

    d.text((215, 36), "P.A.D", font=f_acronym, fill=navy)
    d.rectangle([(215, 102), (610, 106)], fill=gold)
    d.text((215, 116), "PORT AUTONOME DE DOUALA", font=f_sub, fill=navy)
    d.text((215, 148), "Port Authority of Douala", font=f_sub2, fill=(71, 85, 105, 255))

    img.save(out_path, format="PNG")
    return out_path


def _browser_shell(title_bar: str, url: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    w, h = 1280, 720
    img = Image.new("RGB", (w, h), (241, 245, 249))
    d = ImageDraw.Draw(img)

    # Top browser chrome
    d.rectangle([(0, 0), (w, 42)], fill=(30, 41, 59))
    for i, col in enumerate(((239, 68, 68), (245, 158, 11), (34, 197, 94))):
        d.ellipse([(16 + i * 20, 14), (28 + i * 20, 26)], fill=col)
    d.rounded_rectangle([(96, 8), (620, 34)], radius=6, fill=(51, 65, 85))
    d.text((112, 13), url, font=_font(13), fill=(203, 213, 225))

    # App header bar
    d.rectangle([(0, 42), (w, 94)], fill=(12, 45, 92))
    d.text((24, 56), title_bar, font=_font(20, bold=True), fill=(255, 255, 255))
    d.text((980, 60), "Utilisateur : J. MBARGA (DRH)", font=_font(14), fill=(191, 219, 254))
    return img, d


def _draw_sidebar(d: ImageDraw.ImageDraw, active_idx: int) -> None:
    d.rectangle([(0, 94), (240, 720)], fill=(255, 255, 255))
    d.line([(240, 94), (240, 720)], fill=(203, 213, 225), width=1)
    items = [
        "Tableau de bord",
        "Courrier arrivée",
        "Courrier départ",
        "Recherche avancée",
        "Paramétrage",
        "Gestion utilisateurs",
        "Déconnexion",
    ]
    for i, label in enumerate(items):
        y = 114 + i * 52
        if i == active_idx:
            d.rounded_rectangle([(12, y), (228, y + 40)], radius=6, fill=(219, 234, 254))
            d.rectangle([(12, y + 6), (17, y + 34)], fill=(29, 78, 216))
            col = (29, 78, 216)
        else:
            col = (51, 65, 85)
        d.text((30, y + 10), label, font=_font(15, bold=(i == active_idx)), fill=col)


def create_sample_screenshots() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Login screen
    img, d = _browser_shell("GESCIE — Gestion Électronique du Courrier", "https://gescie.pad.cm/connexion")
    d.rounded_rectangle([(390, 165), (890, 585)], radius=14, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    d.rectangle([(390, 165), (890, 232)], fill=(12, 45, 92))
    d.text((465, 186), "CONNEXION À L'APPLICATION", font=_font(20, bold=True), fill=(255, 255, 255))

    d.text((440, 260), "Matricule / Identifiant", font=_font(14, bold=True), fill=(51, 65, 85))
    d.rounded_rectangle([(440, 286), (840, 330)], radius=6, fill=(248, 250, 252), outline=(148, 163, 184), width=2)
    d.text((456, 298), "6331", font=_font(16), fill=(15, 23, 42))

    d.text((440, 354), "Mot de passe", font=_font(14, bold=True), fill=(51, 65, 85))
    d.rounded_rectangle([(440, 380), (840, 424)], radius=6, fill=(248, 250, 252), outline=(148, 163, 184), width=2)
    d.text((456, 392), "••••••••••", font=_font(18), fill=(15, 23, 42))

    d.rounded_rectangle([(440, 460), (840, 512)], radius=8, fill=(29, 78, 216))
    d.text((575, 474), "SE CONNECTER", font=_font(17, bold=True), fill=(255, 255, 255))
    d.text((480, 540), "Port Autonome de Douala — Accès sécurisé", font=_font(13), fill=(100, 116, 139))
    img.save(SAMPLES_DIR / "01_login.png")

    # 2. Dashboard / Interface principale
    img, d = _browser_shell("GESCIE — Tableau de bord", "https://gescie.pad.cm/dashboard")
    _draw_sidebar(d, active_idx=0)
    d.text((274, 116), "Situation générale du courrier", font=_font(22, bold=True), fill=(15, 23, 42))

    cards = [
        ("Courriers Arrivée", "42", (29, 78, 216)),
        ("Courriers Départ", "19", (15, 118, 110)),
        ("En instance", "8", (217, 119, 6)),
        ("Délais échus", "2", (220, 38, 38)),
    ]
    for i, (lbl, val, col) in enumerate(cards):
        x0 = 274 + i * 240
        d.rounded_rectangle([(x0, 164), (x0 + 220, 290)], radius=10, fill=(255, 255, 255), outline=(226, 232, 240), width=2)
        d.rectangle([(x0, 164), (x0 + 220, 172)], fill=col)
        d.text((x0 + 18, 188), lbl, font=_font(14, bold=True), fill=(71, 85, 105))
        d.text((x0 + 18, 224), val, font=_font(36, bold=True), fill=col)

    # Quick links panel
    d.rounded_rectangle([(274, 324), (1234, 670)], radius=10, fill=(255, 255, 255), outline=(226, 232, 240), width=2)
    d.text((298, 346), "Accès rapides & Derniers courriers traités", font=_font(17, bold=True), fill=(15, 23, 42))
    headers = ["N° Interne", "Référence", "Expéditeur", "Objet", "Statut"]
    for j, htxt in enumerate(headers):
        d.text((298 + j * 185, 394), htxt, font=_font(14, bold=True), fill=(71, 85, 105))
    d.line([(294, 422), (1214, 422)], fill=(203, 213, 225), width=2)
    rows = [
        ("ARR-2026-0142", "REF/MIN/084", "Ministère des Transports", "Note circulaire trimestrielle", "Coté"),
        ("ARR-2026-0141", "DG/PAD/209", "Direction Générale", "Validation budget informatique", "En instance"),
        ("DEP-2026-0088", "DRH/115", "DRH — Bureau Courrier", "Convocation comité technique", "Transmis"),
    ]
    for r_idx, row in enumerate(rows):
        ry = 442 + r_idx * 58
        for j, val in enumerate(row):
            d.text((298 + j * 185, ry), val, font=_font(13), fill=(30, 41, 59))
        d.line([(294, ry + 38), (1214, ry + 38)], fill=(241, 245, 249), width=1)
    img.save(SAMPLES_DIR / "02_dashboard.png")

    # 3. Module 1: Courrier arrivée (Enregistrement)
    img, d = _browser_shell("GESCIE — Courrier Arrivée", "https://gescie.pad.cm/courrier-arrivee")
    _draw_sidebar(d, active_idx=1)
    d.text((274, 114), "Gestion du Courrier Arrivée", font=_font(22, bold=True), fill=(15, 23, 42))

    # Action toolbar
    btns = [
        ("Confirmer réception", (15, 118, 110)),
        ("+ Nouveau courrier", (29, 78, 216)),
        ("Transmettre", (37, 99, 235)),
        ("Modifier", (71, 85, 105)),
        ("Documents PDF", (180, 83, 9)),
    ]
    bx = 274
    for btxt, bcol in btns:
        bw = len(btxt) * 9 + 34
        d.rounded_rectangle([(bx, 158), (bx + bw, 198)], radius=6, fill=bcol)
        d.text((bx + 16, 169), btxt, font=_font(13, bold=True), fill=(255, 255, 255))
        bx += bw + 12

    # Form modal preview
    d.rounded_rectangle([(274, 224), (1234, 675)], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    d.rectangle([(274, 224), (1234, 274)], fill=(241, 245, 249))
    d.text((298, 238), "Nouvel enregistrement — Courrier Arrivée", font=_font(16, bold=True), fill=(12, 45, 92))

    fields = [
        ("Type de courrier", "Ordinaire", 298, 296, 420),
        ("Référence externe", "REF-2026-0451", 756, 296, 440),
        ("Expéditeur", "Direction des Opérations Maritimes", 298, 380, 420),
        ("Destinataire", "Direction des Ressources Humaines", 756, 380, 440),
        ("Objet du courrier", "Demande d'affectation d'équipements de sécurité", 298, 464, 898),
    ]
    for flbl, fval, fx, fy, fw in fields:
        d.text((fx, fy), flbl, font=_font(13, bold=True), fill=(71, 85, 105))
        d.rounded_rectangle([(fx, fy + 24), (fx + fw, fy + 62)], radius=6, fill=(248, 250, 252), outline=(148, 163, 184), width=1)
        d.text((fx + 14, fy + 34), fval, font=_font(14), fill=(15, 23, 42))

    d.rounded_rectangle([(980, 590), (1196, 636)], radius=8, fill=(22, 163, 74))
    d.text((1022, 603), "ENREGISTRER", font=_font(15, bold=True), fill=(255, 255, 255))
    img.save(SAMPLES_DIR / "03_courrier_arrivee.png")

    # 4. Module 2: Recherche avancée
    img, d = _browser_shell("GESCIE — Recherche Avancée", "https://gescie.pad.cm/recherche")
    _draw_sidebar(d, active_idx=3)
    d.text((274, 114), "Recherche Avancée & Suivi", font=_font(22, bold=True), fill=(15, 23, 42))

    d.rounded_rectangle([(274, 160), (1234, 330)], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    search_fields = [
        ("Mot-clé / Référence", "REF-2026", 298, 182, 280),
        ("Flux du courrier", "Tous (Arrivée & Départ)", 602, 182, 260),
        ("Période", "01/11/2026 - 30/11/2026", 886, 182, 220),
    ]
    for flbl, fval, fx, fy, fw in search_fields:
        d.text((fx, fy), flbl, font=_font(13, bold=True), fill=(71, 85, 105))
        d.rounded_rectangle([(fx, fy + 24), (fx + fw, fy + 62)], radius=6, fill=(248, 250, 252), outline=(148, 163, 184), width=1)
        d.text((fx + 12, fy + 34), fval, font=_font(13), fill=(15, 23, 42))

    d.rounded_rectangle([(1036, 268), (1208, 308)], radius=6, fill=(29, 78, 216))
    d.text((1068, 280), "RECHERCHER", font=_font(14, bold=True), fill=(255, 255, 255))

    d.rounded_rectangle([(274, 356), (1234, 670)], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    d.text((298, 376), "Résultats trouvés (3 dossiers)", font=_font(15, bold=True), fill=(12, 45, 92))
    for i in range(3):
        ry = 422 + i * 68
        d.rounded_rectangle([(298, ry), (1208, ry + 52)], radius=6, fill=(248, 250, 252), outline=(226, 232, 240), width=1)
        d.text((316, ry + 16), f"ARR-2026-045{i+1}   |   Direction Générale   |   Dossier suivi #{i+1}", font=_font(14), fill=(30, 41, 59))
        d.rounded_rectangle([(1086, ry + 10), (1192, ry + 42)], radius=5, fill=(219, 234, 254))
        d.text((1110, ry + 17), "Ouvrir PDF", font=_font(12, bold=True), fill=(29, 78, 216))
    img.save(SAMPLES_DIR / "04_recherche_avancee.png")


def main() -> None:
    logo = create_pad_logo(ASSETS_DIR / "pad_logo.png")
    create_sample_screenshots()
    print(f"Created PAD logo: {logo}")
    print(f"Created sample screenshots in: {SAMPLES_DIR}")


if __name__ == "__main__":
    main()
