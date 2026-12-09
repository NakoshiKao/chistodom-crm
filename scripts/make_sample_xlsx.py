"""Создаёт samples/kunden_import_beispiel.xlsx — образец файла для импорта клиентов.
Клиенты вымышленные. Есть «грязные» строки, чтобы показать, как импорт с ними справляется."""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

ROWS = [
    ("Name", "Telefon", "E-Mail", "Adresse", "PLZ", "Notiz"),
    ("Sabine Krüger", "0176 23456781", "sabine.krueger@example.de", "Parkallee 12", "28209", "Hund im Haushalt"),
    ("Thomas Becker", "+49 151 22334455", "", "Osterdeich 45", "28203", ""),
    ("Fatma Yıldız", "0049 160 9876543", "f.yildiz@example.de", "Waller Heerstraße 101", "28219", "Ecksofa, hell"),
    ("Jens Hoffmann", 15712345678, "", "Hollerallee 7", "28209", "Telefon als Zahl gespeichert"),
    ("Monika Schulz", "0421 3456789", "", "Am Wall 150", "28195", "Festnetz"),
    ("Andrei Popescu", "0172-555 66 77", "", "Gröpelinger Heerstraße 230", "28237", ""),
    ("Claudia Wagner", "0176/88877766", "claudia.w@example.de", "Schwachhauser Heerstraße 88", "28211", ""),
    ("Peter Neumann", "+49 (0)170 4443332", "", "Lüneburger Straße 3", "28205", ""),
    ("Svetlana Orlova", "01590 1122334", "", "Kirchhuchtinger Landstraße 12", "28259", "spricht Russisch"),
    ("Michael Braun", "0162 7778889", "", "Bismarckstraße 20", "28203", ""),
    ("Sabine Krüger", "0176 2345 6781", "", "", "", "Dublette (gleiche Nummer)"),
    ("Ohne Telefon", "", "", "Delmestraße 1", "28199", "Fehler: keine Nummer"),
    ("", "0176 1010101", "", "", "", "Fehler: kein Name"),
    ("Kurze Nummer", "12345", "", "", "", "Fehler: Nummer zu kurz"),
]


def main():
    out = Path(__file__).resolve().parent.parent / "samples" / "kunden_import_beispiel.xlsx"
    out.parent.mkdir(exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Kunden"
    for row in ROWS:
        ws.append(row)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col, width in zip("ABCDEF", (22, 20, 28, 32, 8, 30), strict=True):
        ws.column_dimensions[col].width = width
    wb.save(out)
    print(out)


if __name__ == "__main__":
    main()
