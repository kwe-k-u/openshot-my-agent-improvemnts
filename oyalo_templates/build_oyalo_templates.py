"""Builds the Oyalo carousel slide templates for the photo/thumbnail editor.

Output: oyalo_templates.json (a list of canvas-template entries in the editor's own format).
Run install_oyalo_templates.py (with the editor closed) to merge them into the editor's template list.

Layout numbers are in "card" units (334 x 405, the size of the reference slides) and scaled to the
1080 x 1350 canvas (4:5, Instagram carousel size).
"""
import base64
import io
import json
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1080 / 334.0
W, H = 1080, 1350

# palette
DARK_BG, LIGHT_BG = "#0d1630", "#f6f8fc"
DARK_CIRCLE, LIGHT_CIRCLE = "#172347", "#e3e8f1"
BLUE, BLUE_SOFT = "#2563eb", "#5b9cf5"
WHITE, INK = "#ffffff", "#0d1630"
MUTED_DARK, MUTED_LIGHT = "#a9b6d3", "#3d4660"
GRAY_DARK, GRAY_LIGHT = "#8a93a8", "#8b93a6"
CARD_DARK, CARD_LIGHT = "#1a2540", "#ffffff"

HEAD = "Axiforma ExtraBold"
BOLD = "Axiforma SemiBold"      # plain "Axiforma Bold" is not registered with Qt
SEMI = "Axiforma SemiBold"
MED = "Axiforma Medium"
HEAD_SCALE = 0.93          # Axiforma runs wider than the reference typeface

_FONT_DIR = r"C:\Windows\Fonts"


def adv(text, size):
    """Width in card units of `text` in the heading font, plus a word space (for two-colour headings)."""
    try:
        f = ImageFont.truetype(os.path.join(_FONT_DIR, "Kastelov  Axiforma ExtraBold.otf"), 100)
        return f.getlength(text) * size * HEAD_SCALE / 100.0 + size * HEAD_SCALE * 0.28
    except Exception:
        return len(text) * size * 0.6

TEXT_STYLE = {
    "outline_color": "#ff000000", "outline_width": 0, "gradient": False, "color2": "#ffffa200",
    "shadow": False, "shadow_color": "#a0000000", "shadow_dist": 6, "curve": 0, "spacing": 0,
    "box": False, "box_color": "#ffe5252a", "box_radius": 15, "shadow_blur": 0, "italic": False, "bold": False,
}


def argb(color):
    return "#ff" + color.lstrip("#")


class Slide:
    def __init__(self, name, dark, n, total):
        self.name, self.dark, self.n, self.total = name, dark, n, total
        self.items = []
        self.bg = DARK_BG if dark else LIGHT_BG
        self.ink = WHITE if dark else INK
        self.accent = BLUE_SOFT if dark else BLUE
        self.muted = MUTED_DARK if dark else MUTED_LIGHT
        self.gray = GRAY_DARK if dark else GRAY_LIGHT
        self.card = CARD_DARK if dark else CARD_LIGHT

    # ---- primitives (card units)
    def shape(self, name, x, y, w, h, color, radius=0, ellipse=False, opacity=1.0, rot=0.0):
        self.items.append({
            "kind": "shape", "x": x * S, "y": y * S, "w": w * S, "h": h * S, "rot": rot, "opacity": opacity,
            "name": name, "name_custom": True, "visible": True, "slot": False,
            "color": argb(color), "radius": radius * S, "ellipse": ellipse, "arrow": False, "line": 11})

    def text(self, name, text, x, y, w, size, color, family=HEAD, align="left", line=1.25, lines=1, **style):
        d = dict(TEXT_STYLE)
        if family == HEAD:
            size *= HEAD_SCALE
        d.update(family=family, size=round(size * S), align=align, color=argb(color))
        d.update(style)
        self.items.append(dict({
            "kind": "text", "x": x * S, "y": y * S, "w": w * S, "h": size * S * line * lines, "rot": 0.0,
            "opacity": 1.0, "name": name, "name_custom": True, "visible": True, "slot": False, "text": text}, **d))

    def photo(self, name, x, y, w, h, radius):
        self.items.append({
            "kind": "image", "x": x * S, "y": y * S, "w": w * S, "h": h * S, "rot": 0.0, "opacity": 1.0,
            "name": name, "name_custom": True, "visible": True, "slot": True,
            "key": None, "zoom": 1.0, "fx": 0.5, "fy": 0.5, "radius": radius * S})

    # ---- shared chrome
    def chrome(self, last=False):
        self.shape("Corner circle", 150, -80, 250, 245, DARK_CIRCLE if self.dark else LIGHT_CIRCLE, ellipse=True)
        self.text("Logo", "Oyalo", 24, 24, 90, 19, self.ink)
        self.text("Logo dot", ".", 72, 24, 20, 19, BLUE_SOFT if self.dark else BLUE)
        self.text("Counter", "%d / %d" % (self.n, self.total), 206, 29, 100, 8.5, self.gray, family=SEMI, align="right")
        # progress dots
        x = 24
        for i in range(self.total):
            if i == self.n - 1:
                self.shape("Progress active", x, 378, 14, 4, BLUE_SOFT if self.dark else BLUE, radius=2)
                x += 14 + 5
            else:
                self.shape("Progress dot", x, 378, 4, 4, "#2d3a5c" if self.dark else "#c9d1e0", ellipse=True)
                x += 9
        if not last:
            self.text("Swipe", "Swipe  →", 206, 373, 100, 8.5, self.gray, family=SEMI, align="right")

    def heading(self, lines, y, size=25, pitch=26):
        """lines: list of (text, accent?)."""
        for i, (t, accent) in enumerate(lines):
            self.text("Heading %d" % (i + 1), t, 24, y + i * pitch, 300, size,
                      self.accent if accent else self.ink, family=HEAD)

    def body(self, text, y, lines=3, size=12.5, width=262):
        self.text("Body", text, 24, y, width, size, self.muted, family=MED, line=1.5, lines=lines)

    def to_entry(self):
        return {"name": self.name, "w": W, "h": H, "page": {"bg": self.bg, "items": self.items}}


# ---------------------------------------------------------------- slide kinds
def cover(name, total, tag, l1, l2, sub, dark=True):
    s = Slide(name, dark, 1, total)
    s.chrome()
    s.shape("Tag border", 24, 66, 98, 19, BLUE_SOFT, radius=9.5)
    s.shape("Tag fill", 24.7, 66.7, 96.6, 17.6, s.bg, radius=8.8)
    s.text("Tag", tag, 24, 70.5, 98, 7, BLUE_SOFT, family=BOLD, align="center", spacing=3)
    s.heading([(l1, False), (l2, True)], 93, size=33, pitch=34)
    s.text("Subtitle", sub, 24, 175, 280, 11, MUTED_DARK, family=MED)
    s.photo("Photo", 24, 191, 276, 170, 110)
    return s


def step(name, n, total, number, head, body, dark, note=None, body_lines=3):
    s = Slide(name, dark, n, total)
    s.chrome()
    s.text("Step number", number, 24, 64, 200, 78, BLUE_SOFT if dark else BLUE, family=HEAD)
    if note:
        s.heading(head, 186, size=25, pitch=24)
        s.body(body, 246, lines=body_lines)
        s.shape("Note box", 24, 315, 276, 38, WHITE, radius=5)
        s.shape("Note bar", 24, 315, 3, 38, BLUE, radius=1.5)
        s.text("Note", note, 34, 322, 260, 9.2, INK, family=MED, line=1.4, lines=2)
    else:
        body_y = 356 - 18.75 * body_lines
        s.heading(head, body_y - 14 - 24 * len(head), size=25, pitch=24)
        s.body(body, body_y, lines=body_lines)
    return s


def cards(name, n, total, head, items, dark, top=96, pitch=66, height=58, head_y=57):
    s = Slide(name, dark, n, total)
    s.chrome()
    s.heading(head, head_y, size=25, pitch=26)
    for i, (title, desc) in enumerate(items):
        y = top + i * pitch
        off = (height - 58) / 2.0
        s.shape("Card %d" % (i + 1), 24, y, 276, height, s.card, radius=9, opacity=1.0)
        s.text("Card %d title" % (i + 1), title, 35, y + 10 + off, 250, 11.5, s.accent, family=BOLD)
        s.text("Card %d text" % (i + 1), desc, 35, y + 28 + off, 255, 9, s.muted if not dark else "#c4cde2",
               family=MED, line=1.4, lines=2)
    return s


def checklist(name, n, total, head, items, dark, head_split=None):
    s = Slide(name, dark, n, total)
    s.chrome()
    first, second, gap = head
    s.text("Heading 1", first, 24, 57, 200, 25, s.ink)
    s.text("Heading 2", second, 24 + gap, 57, 220, 25, s.accent)
    for i, t in enumerate(items):
        y = 118 + i * 46
        s.shape("Tick %d" % (i + 1), 24, y, 18, 18, BLUE_SOFT if dark else BLUE, ellipse=True)
        s.text("Tick mark %d" % (i + 1), "✓", 24, y + 2.2, 18, 9.5, DARK_BG if dark else WHITE,
               family=HEAD, align="center")
        s.text("Check %d" % (i + 1), t, 52, y + 0.5, 235, 12, s.ink, family=MED, line=1.25, lines=2)
    return s


def closing(name, n, total, sub, dark=True, small_photo=True):
    s = Slide(name, dark, n, total)
    s.chrome(last=True)
    s.photo("Photo", 24, 52, 276, 165, 110)
    s.text("Label", "SAVE THIS POST", 24, 238, 200, 7.2, BLUE_SOFT, family=BOLD, spacing=2)
    s.text("Heading 1", "Save this for", 24, 250, 300, 25, WHITE)
    s.text("Heading 2", "later", 24 + adv("Save this for", 25), 250, 100, 25, BLUE_SOFT)
    s.text("Subtitle", sub, 24, 288, 262, 10.5, MUTED_DARK, family=MED, line=1.45, lines=2)
    s.shape("Button", 24, 334, 226, 29, BLUE, radius=14.5)
    s.text("Button text", "Link in bio to plan your study abroad", 24, 341, 226, 9.5, WHITE, family=BOLD, align="center")
    return s


# ---------------------------------------------------------------- the three decks
def deck_funding():
    t = 8
    out = [
        cover("Oyalo Funding 1 - Cover", t, "FUNDING GUIDE", "How to find", "scholarships", "Where to look and how to apply."),
        step("Oyalo Funding 2 - Step (light)", 2, t, "01", [("Start with", False), ("your school", True)],
             "Most schools list their own scholarships on a funding or financial aid page. Look there first.", False),
        step("Oyalo Funding 3 - Step (dark)", 3, t, "02", [("Search government", False), ("and country schemes", True)],
             "Many governments and organisations fund international students. Look for schemes that are open to "
             "students from your country.", True, body_lines=4),
        step("Oyalo Funding 4 - Step (light)", 4, t, "03", [("Read the eligibility", False), ("twice", True)],
             "Check the course, level, nationality and grade rules before you spend time on an application.", False),
        step("Oyalo Funding 5 - Step (dark)", 5, t, "04", [("Get your documents", False), ("ready", True)],
             "Transcripts, a CV, references and a personal statement are asked for again and again. Have them ready "
             "before a deadline appears.", True, body_lines=4),
        step("Oyalo Funding 6 - Step with note (light)", 6, t, "05", [("Apply early and", False), ("apply widely", True)],
             "Do not rely on one scholarship. Apply to several, and send every application before its deadline.", False,
             note="Keep a simple list of each scholarship, its deadline and what it needs."),
        checklist("Oyalo Funding 7 - Checklist (dark)", 7, t, ("Scholarship", "checklist", adv("Scholarship", 25)),
                  ["I know the deadline", "I meet every eligibility rule", "My documents are ready",
                   "My personal statement is tailored", "Someone has checked my application"], True),
        closing("Oyalo Funding 8 - Save this", 8, t,
                "We show you the schools that suit you, plus the scholarships and financing open to you."),
    ]
    return out


def deck_shortlist():
    t = 6
    s2 = cards("Oyalo Shortlist 2 - Cards (light)", 2, t, [("Match schools to", False), ("your goal", True)],
               [("Research career", "Look for strong research departments and supervisors in your field."),
                ("Fast route to work", "Look for programmes with internships and links to employers."),
                ("Tight budget", "Look for schools with scholarships and a lower cost of living.")],
               False, top=116, pitch=83, height=76)
    s3 = cards("Oyalo Shortlist 3 - Cards (dark)", 3, t, [("Build a balanced", False), ("shortlist", True)],
               [("Reach", "A school that is a stretch for your grades."),
                ("Good fit", "A school where you clearly meet the requirements."),
                ("Safe", "A school where you are very likely to be admitted.")],
               True, top=116, pitch=83, height=76)
    return [
        cover("Oyalo Shortlist 1 - Cover", t, "SHORTLIST GUIDE", "Which schools", "should you", "A simple way to build your shortlist.")
        if False else _shortlist_cover(t),
        s2, s3,
        step("Oyalo Shortlist 4 - Step (light)", 4, t, "01", [("Compare them side", False), ("by side", True)],
             "Put your schools in one table: course, cost, deadline, scholarships and location. The best choice often "
             "becomes clear.", False, body_lines=3),
        step("Oyalo Shortlist 5 - Step (dark)", 5, t, "02", [("Talk to people who", False), ("have been there", True)],
             "Ask current students and alumni what daily life and support are really like for international students.",
             True),
        closing("Oyalo Shortlist 6 - Save this", 6, t,
                "Tell us where you want to go and we recommend the schools that best suit you."),
    ]


def _shortlist_cover(t):
    s = Slide("Oyalo Shortlist 1 - Cover", True, 1, t)
    s.chrome()
    s.shape("Tag border", 24, 66, 98, 19, BLUE_SOFT, radius=9.5)
    s.shape("Tag fill", 24.7, 66.7, 96.6, 17.6, s.bg, radius=8.8)
    s.text("Tag", "SHORTLIST GUIDE", 24, 70.5, 98, 7, BLUE_SOFT, family=BOLD, align="center", spacing=3)
    s.heading([("Which schools", False), ("should you", False), ("consider?", True)], 93, size=33, pitch=34)
    s.text("Subtitle", "A simple way to build your shortlist.", 24, 210, 280, 11, MUTED_DARK, family=MED)
    s.photo("Photo", 24, 224, 276, 140, 100)
    return s


def deck_visa():
    t = 7
    cover_s = cover("Oyalo Visa 1 - Cover", t, "VISA BASICS", "Student visas:", "what to check",
                    "Before you apply, wherever you are going.")
    d = [
        cover_s,
        step("Oyalo Visa 2 - Step with note (light)", 2, t, "01", [("Rules differ by", False), ("country", True)],
             "Every country sets its own student visa rules, and they change. Always confirm the latest on the "
             "official government website.", False,
             note="Never rely on a social media post for visa rules. Use the official source.", body_lines=3),
        cards("Oyalo Visa 3 - Commonly asked for (dark)", 3, t, [("Commonly", False)],
              [("Admission", "Proof that a school has accepted you."),
               ("Funds", "Proof that you can pay tuition and living costs."),
               ("Passport", "A passport that stays valid for your whole stay."),
               ("Records", "Medical checks or police records, depending on the country.")],
              True, top=100, pitch=66, height=58),
        cards("Oyalo Visa 4 - Where to check (light)", 4, t, [("Where to", False)],
              [("United States", "travel.state.gov"), ("United Kingdom", "gov.uk"),
               ("Canada", "canada.ca"), ("Australia", "immi.homeaffairs.gov.au")],
              False, top=100, pitch=66, height=58),
        step("Oyalo Visa 5 - Step (dark)", 5, t, "02", [("Start", False), ("early", True)],
             "Visas take time to process. Apply as soon as you have your admission so a delay does not cost you your "
             "start date.", True, body_lines=3),
        checklist("Oyalo Visa 6 - Checklist (light)", 6, t, ("Visa prep", "checklist", adv("Visa prep", 25)),
                  ["Passport valid for your whole stay", "Admission letter saved", "Proof of funds ready",
                   "Official website bookmarked", "Application dates noted"], False),
        closing("Oyalo Visa 7 - Save this", 7, t, "Plan your study abroad one clear step at a time."),
    ]
    # two-colour headings that were split across items on the reference slides
    s3, s4 = d[2], d[3]
    s3.items = [i for i in s3.items if i["name"] != "Heading 1"]
    s3.text("Heading 1", "Commonly", 24, 57, 200, 25, WHITE)
    s3.text("Heading 2", "asked for", 24 + adv("Commonly", 25), 57, 200, 25, BLUE_SOFT)
    s4.items = [i for i in s4.items if i["name"] != "Heading 1"]
    s4.text("Heading 1", "Where to", 24, 57, 200, 25, INK)
    s4.text("Heading 2", "check", 24 + adv("Where to", 25), 57, 200, 25, BLUE)
    return d


# ---------------------------------------------------------------- preview thumbnails
def _font(size):
    for p in (os.path.join(os.path.dirname(HERE), "openshot-qt", "build", "exe-latest", "resources", "fonts",
                           "manrope-800.woff"),):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    return ImageFont.load_default()


def thumb(entry):
    k = 200.0 / W
    img = Image.new("RGB", (200, int(H * k)), entry["page"]["bg"])
    dr = ImageDraw.Draw(img)
    for it in entry["page"]["items"]:
        x, y, w, h = it["x"] * k, it["y"] * k, it["w"] * k, it["h"] * k
        if it["kind"] == "shape":
            col = "#" + it["color"][3:]
            if it["ellipse"]:
                dr.ellipse([x, y, x + w, y + h], fill=col)
            else:
                dr.rounded_rectangle([x, y, x + w, y + h], radius=it["radius"] * k, fill=col)
        elif it["kind"] == "image":
            dr.rounded_rectangle([x, y, x + w, y + h], radius=it["radius"] * k, fill="#3a4a73")
        elif it["kind"] == "text":
            size = max(4, int(it["size"] * k))
            f = _font(size)
            t = it["text"]
            tx = x
            if it["align"] == "center":
                tx = x + (w - dr.textlength(t, font=f)) / 2
            elif it["align"] == "right":
                tx = x + w - dr.textlength(t, font=f)
            dr.text((tx, y), t, font=f, fill="#" + it["color"][3:])
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def main():
    entries = []
    for deck in (deck_funding(), deck_shortlist(), deck_visa()):
        for slide in deck:
            e = slide.to_entry()
            e["thumb"] = thumb(e)
            entries.append(e)
    out = os.path.join(HERE, "oyalo_templates.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(entries, fh)
    print("wrote", len(entries), "templates ->", out)


if __name__ == "__main__":
    main()
