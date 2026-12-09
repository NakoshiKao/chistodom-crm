"""PDF счёта (A4, DIN 5008: адрес в окне конверта). Текст счёта — по-немецки: это документ для клиента.
Шрифт DejaVu Sans лежит в app/fonts — в нём есть €, умлауты и буквы вроде ł, ş."""
from datetime import date
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from app.domain.maps import CITY
from app.domain.money import format_eur

FONTS = Path(__file__).resolve().parent.parent / "fonts"
GREY = (110, 110, 110)
LINE = (200, 200, 200)


def _d(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y") if iso else "—"


def _eur(cents: int) -> str:
    return format_eur(cents).replace(" ", " ")


def _qty(q) -> str:
    q = float(q)
    return (f"{q:.0f}" if q == int(q) else f"{q:.2f}".rstrip("0")).replace(".", ",")


class _Doc(FPDF):
    def __init__(self, data: dict):
        super().__init__(format="A4")
        self.data = data
        self.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
        self.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
        self.set_margins(20, 15, 20)
        self.set_auto_page_break(True, margin=40)
        self.set_title(f"Rechnung {data['number']}")
        self.set_author(data["seller"]["co_name"])
        self.set_creator("ChistoDom CRM")

    def header(self):
        if self.data.get("placeholder"):
            with self.local_context(text_color=(235, 235, 235)):
                self.set_font("DejaVu", "B", 90)
                with self.rotation(35, 105, 160):
                    self.text(30, 190, "MUSTER")
        s = self.data["seller"]
        self.set_font("DejaVu", "B", 15)
        self.cell(0, 8, s["co_name"], new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R")
        self.set_font("DejaVu", "", 8.5)
        self.set_text_color(*GREY)
        for line in (s["co_street"], s["co_city"], s["co_phone"], s["co_email"]):
            if line:
                self.cell(0, 4, line, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R")
        self.set_text_color(0)

    def footer(self):
        s = self.data["seller"]
        self.set_y(-30)
        self.set_draw_color(*LINE)
        self.line(20, self.get_y(), 190, self.get_y())
        self.ln(1.5)
        self.set_font("DejaVu", "", 7.5)
        self.set_text_color(*GREY)
        tax = " · ".join(x for x in (f"Steuernummer {s['co_tax_no']}" if s["co_tax_no"] else "",
                                     f"USt-IdNr. {s['co_vat_id']}" if s["co_vat_id"] else "") if x)
        cols = [
            [s["co_name"], s["co_owner"], s["co_street"], s["co_city"]],
            [s["co_phone"], s["co_email"], tax],
            [s["co_bank"], f"IBAN {s['co_iban']}" if s["co_iban"] else "", f"BIC {s['co_bic']}" if s["co_bic"] else ""],
        ]
        y = self.get_y()
        widths = (55, 55, 60)
        x = 20
        for col, w in zip(cols, widths, strict=True):
            self.set_xy(x, y)
            self.multi_cell(w, 3.6, "\n".join(v for v in col if v), new_x=XPos.RIGHT, new_y=YPos.TOP)
            x += w
        self.set_xy(20, -10)
        self.cell(0, 4, f"Seite {self.page_no()}/{{nb}}", align="R")
        self.set_text_color(0)


def render(data: dict) -> bytes:
    pdf = _Doc(data)
    pdf.add_page()
    s, b = data["seller"], data["buyer"]
    storno = data["kind"] == "storno"

    # окно конверта: строка отправителя и адрес получателя (DIN 5008, форма B)
    pdf.set_xy(20, 50)
    pdf.set_font("DejaVu", "", 7)
    pdf.set_text_color(*GREY)
    pdf.cell(85, 4, " · ".join(x for x in (s["co_name"], s["co_street"], s["co_city"]) if x))
    pdf.set_text_color(0)
    pdf.set_xy(20, 56)
    pdf.set_font("DejaVu", "", 10.5)
    plz = b["postal_code"]
    if plz and not any(ch.isalpha() for ch in plz):
        plz = f"{plz} {CITY}"                 # в заявке часто только индекс — город добавляем
    pdf.multi_cell(85, 5, "\n".join(x for x in (b["name"], b["address"], plz) if x))

    # справа: номер, даты
    meta = [("Rechnungsnummer", data["number"]), ("Rechnungsdatum", _d(data["issued_on"])),
            ("Leistungsdatum", _d(data["service_date"])), ("Kundennummer", str(data["client_id"])),
            ("Auftrag", f"#{data['lead_id']}")]
    if storno:
        meta.insert(1, ("Storno zu", data["cancels"]["number"]))
    y = 52
    for label, value in meta:
        pdf.set_xy(120, y)
        pdf.set_font("DejaVu", "", 9)
        pdf.set_text_color(*GREY)
        pdf.cell(35, 5, label)
        pdf.set_text_color(0)
        pdf.set_font("DejaVu", "B" if label == "Rechnungsnummer" else "", 9)
        pdf.cell(35, 5, value, align="R")
        y += 5

    pdf.set_xy(20, 100)
    pdf.set_font("DejaVu", "B", 14)
    pdf.cell(0, 8, ("Stornorechnung " if storno else "Rechnung ") + data["number"],
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("DejaVu", "", 9.5)
    if storno:
        pdf.multi_cell(0, 5, f"Hiermit stornieren wir die Rechnung {data['cancels']['number']} vom "
                             f"{_d(data['cancels']['issued_on'])}. Grund: {data['reason']}",
                       new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    else:
        pdf.multi_cell(0, 5, "Für unsere Leistungen erlauben wir uns, wie folgt zu berechnen:",
                       new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    # позиции
    pdf.set_font("DejaVu", "", 9)
    pdf.set_draw_color(*LINE)
    with pdf.table(col_widths=(10, 78, 18, 20, 22, 22), text_align=("RIGHT", "LEFT", "RIGHT", "LEFT", "RIGHT", "RIGHT"),
                   line_height=5.5, borders_layout="HORIZONTAL_LINES",
                   first_row_as_headings=True) as table:
        head = table.row()
        for h in ("Pos.", "Leistung", "Menge", "Einheit", "Einzelpreis", "Gesamt"):
            head.cell(h)
        for i, line in enumerate(data["lines"], 1):
            row = table.row()
            for v in (str(i), line["title"], _qty(line["quantity"]), line["unit"], _eur(line["price_cents"]),
                      _eur(line["total_cents"])):
                row.cell(v)
    pdf.ln(2)

    def total_row(label, cents, bold=False):
        pdf.set_x(110)
        pdf.set_font("DejaVu", "B" if bold else "", 10 if bold else 9)
        pdf.cell(50, 6, label)
        pdf.cell(30, 6, _eur(cents), align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    if data["discount_cents"] or data["adjustment_cents"]:
        total_row("Zwischensumme", data["subtotal_cents"])
    if data["discount_cents"]:
        total_row(f"Rabatt {data['discount_pct']} %", -data["discount_cents"])
    if data["adjustment_cents"]:
        total_row("Anpassung vor Ort", data["adjustment_cents"])
    pdf.set_draw_color(0)
    pdf.line(110, pdf.get_y() + .5, 190, pdf.get_y() + .5)
    pdf.ln(1)
    total_row("Gesamtbetrag", data["total_cents"], bold=True)
    tax = data["tax"]
    if tax["mode"] == "vat":
        total_row("darin Nettobetrag", tax["net_cents"])
        total_row(f"darin enthaltene USt. {tax['rate']} %", tax["vat_cents"])
    pdf.ln(4)

    pdf.set_font("DejaVu", "", 9.5)
    texts = []
    if tax["mode"] == "small_business":
        texts.append("Gemäß § 19 UStG wird keine Umsatzsteuer berechnet (Kleinunternehmerregelung).")
    if storno:
        texts.append("Der Betrag wird mit der ursprünglichen Rechnung verrechnet bzw. erstattet.")
    elif data["paid"]:
        method = f" ({data['paid']['method']})" if data["paid"]["method"] else ""
        texts.append(f"Betrag dankend erhalten am {_d(data['paid']['date'])}{method}.")
    else:
        pay = f"Bitte überweisen Sie den Betrag bis zum {_d(data['due_on'])} ohne Abzug"
        if s["co_iban"]:
            pay += f" auf das Konto IBAN {s['co_iban']}"
            if s["co_bank"]:
                pay += f" ({s['co_bank']})"
        texts.append(pay + f". Verwendungszweck: {data['number']}.")
    if data["note"] and not storno:
        texts.append(data["note"])
    for text in texts:
        pdf.multi_cell(0, 5, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1.5)
    return bytes(pdf.output())
