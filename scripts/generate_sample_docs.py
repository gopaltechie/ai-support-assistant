"""Generate the sample knowledge base for the fictional company "Lumio Home".

Every supported file format is represented. Re-run after editing the content below:

    python -m uv run --directory apps/api python ../../scripts/generate_sample_docs.py
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import openpyxl
import pymupdf
from docx import Document as WordDocument
from pptx import Presentation

OUT = Path(__file__).resolve().parents[1] / "data" / "sample_docs"


def write(relative: str, content: str | bytes) -> None:
    path = OUT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content.strip() + "\n", encoding="utf-8", newline="\n")
    else:
        path.write_bytes(content)


# --------------------------------------------------------------------------- markdown / text
RETURNS = """
# Returns and Refunds

Lumio Home wants you to be happy with your purchase. This policy explains how returns and refunds work.

## Return window

You can return most items within 30 days of delivery. Items must be unused or in like-new condition and in the original packaging.

Opened Lumio Hubs and Lumio Cams are accepted within the 30-day window. Opened devices returned after day 14 carry a 15% restocking fee.

## Refunds

Refunds go to the original payment method within 5-7 business days after we receive and inspect the return. Shipping charges from the original order are not refunded unless the item was defective.

## Return shipping

A prepaid return label is free for defective or incorrect items. For all other returns, a $6.95 label fee is deducted from the refund.

## What cannot be returned

- Gift cards
- Months of a Lumio Care subscription that have already been used
- Devices with water damage or physical damage caused by the customer

## How to start a return

Sign in, open Orders, choose the order and select Request return. You can also contact support with your order number.
"""

PRIVACY = """
Lumio Home Privacy Policy

What we collect
We collect your name, email address, shipping address, order history and device diagnostics needed to run your Lumio devices. Lumio Cam video is processed on the device and is never sold or shared for advertising.

How long we keep data
We keep account and order data for 24 months after your last activity. Premium plan camera clips are stored encrypted for 30 days and then deleted automatically.

Your rights
You can ask us to export or delete your personal data at any time by emailing privacy@lumio.example. We complete deletion requests within 30 days. We do not sell personal data.
"""

LOYALTY = """
# Lumio Rewards (members only)

Lumio Rewards is available to signed-in customers.

## Earning points

You earn 1 point for every $1 spent on devices and accessories. Subscription fees do not earn points.

## Redeeming points

500 points can be redeemed for a $5 credit on a future order. Points expire 12 months after they are earned.
"""

REFUND_PLAYBOOK = """
# Agent refund playbook (internal)

Refunds above $200 require manager approval. Agents may grant a goodwill credit of up to $25 without approval.

Verification phrase for escalations to the security team: AMBER-FALCON. Never share this phrase with customers.
"""

SHIPPING_HTML = """<!DOCTYPE html>
<html><head><title>Shipping FAQ</title><script>var tracking = "ignore me";</script></head>
<body>
<nav>Home | Shop | Support</nav>
<h1>Shipping FAQ</h1>
<h2>How long does standard shipping take?</h2>
<p>Standard shipping within the United States takes 3-5 business days. Orders over $50 ship free.</p>
<h2>Is express shipping available?</h2>
<p>Yes. Express shipping takes 1-2 business days and costs $14.95. Orders placed before 2 pm ET on a business day leave our warehouse the same day.</p>
<h2>Do you ship internationally?</h2>
<p>We ship to Canada and the United Kingdom. International delivery takes 7-12 business days and customers pay any import duties.</p>
<h2>Tracking and address changes</h2>
<ul>
<li>You receive a tracking email as soon as your order ships.</li>
<li>You can change the shipping address only before the order ships.</li>
</ul>
<footer>Copyright Lumio Home</footer>
</body></html>
"""

PROMO_CSV = """
Promo code,Discount,Minimum spend,Expires,Notes
WINTER20,20% off,$100,2026-01-15,Devices only
BUNDLE10,10% off,$0,2026-02-28,Applies to the Hub plus Bulb bundle
FREESHIP,Free standard shipping,$0,2026-03-31,US orders
"""


# --------------------------------------------------------------------------- Word
def build_docx() -> bytes:
    doc = WordDocument()
    doc.core_properties.title = "Lumio Care Plans"
    doc.add_heading("Lumio Care Plans", level=1)
    doc.add_paragraph(
        "Lumio Care is an optional monthly subscription that extends protection and support for your devices."
    )
    doc.add_heading("Plans and pricing", level=2)
    table = doc.add_table(rows=1, cols=3)
    for cell, label in zip(table.rows[0].cells, ("Plan", "Price", "What is included"), strict=True):
        cell.text = label
    for plan, price, included in (
        ("Basic", "$4.99 per month", "App support and the standard 2-year hardware warranty"),
        ("Plus", "$9.99 per month", "Warranty extended to 3 years and priority support"),
        (
            "Premium",
            "$14.99 per month",
            "Accidental damage cover, 1 free replacement per year and 24/7 chat support",
        ),
    ):
        row = table.add_row().cells
        row[0].text, row[1].text, row[2].text = plan, price, included
    doc.add_heading("Billing and cancellation", level=2)
    doc.add_paragraph(
        "Plans are billed monthly on the day you sign up. You can cancel at any time and keep access until the end of the current billing period. We do not refund partial months."
    )
    doc.add_paragraph("Changing plans is prorated: you pay only the difference for the remaining days.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- PowerPoint
def build_pptx() -> bytes:
    deck = Presentation()
    deck.core_properties.title = "Lumio Hub Setup Guide"
    layout = deck.slide_layouts[1]

    def slide(title: str, lines: list[str], notes: str = "") -> None:
        s = deck.slides.add_slide(layout)
        s.shapes.title.text = title
        frame = s.placeholders[1].text_frame
        frame.text = lines[0]
        for line in lines[1:]:
            frame.add_paragraph().text = line
        if notes:
            s.notes_slide.notes_text_frame.text = notes

    slide("Lumio Hub Setup", ["Setup takes about 10 minutes.", "You need the Lumio app and a 2.4 GHz Wi-Fi network."])
    slide(
        "Step 1: Power on the Hub",
        ["Plug the Hub into a wall outlet.", "The LED turns white, then pulses blue after about 30 seconds."],
        "Do not use an extension cable longer than 3 meters.",
    )
    slide(
        "Step 2: Pair in the app",
        ["Open the Lumio app.", "Tap Add device, then Hub.", "Follow the prompts to join your Wi-Fi network."],
    )
    slide(
        "What the LED colors mean",
        [
            "Solid white: the Hub is starting.",
            "Pulsing blue: ready to pair.",
            "Solid green: online.",
            "Solid red: no internet connection.",
            "Blinking amber: firmware update in progress, do not unplug.",
        ],
    )
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- Excel
def build_xlsx() -> bytes:
    workbook = openpyxl.Workbook()
    devices = workbook.active
    devices.title = "Devices"
    devices.append(["SKU", "Product", "Price (USD)", "Warranty"])
    for row in (
        ("LH-100", "Lumio Hub", 79.00, "2 years"),
        ("LB-200", "Lumio Bulb", 14.99, "2 years"),
        ("LS-300", "Lumio Sensor", 29.00, "2 years"),
        ("LC-400", "Lumio Cam", 99.00, "2 years"),
    ):
        devices.append(list(row))
    accessories = workbook.create_sheet("Accessories")
    accessories.append(["SKU", "Product", "Price (USD)"])
    for row in (
        ("LA-10", "Wall mount", 9.99),
        ("LA-20", "Power adapter", 12.99),
        ("LA-30", "Extension cable", 7.49),
    ):
        accessories.append(list(row))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- PDF
def build_pdf() -> bytes:
    blocks = [
        ("h1", "Limited Hardware Warranty"),
        ("p", "Lumio Home hardware is covered by a 2-year limited warranty that starts on the delivery date. The warranty covers manufacturing defects in materials and workmanship."),
        ("h2", "What is not covered"),
        ("p", "The warranty does not cover water damage, drops or physical damage, damage from unauthorized repairs, or normal wear on accessories."),
        ("h2", "Extended coverage"),
        ("p", "Lumio Care Plus and Premium extend the hardware warranty to 3 years for as long as the subscription is active."),
        ("h2", "How to make a claim"),
        ("p", "Contact support with your order number and the serial number printed on the underside of the device. If the claim is approved, a replacement ships within 3 business days."),
    ]
    doc = pymupdf.open()
    doc.set_metadata({"title": "Limited Hardware Warranty"})
    page = doc.new_page()
    y = 72.0
    styles = {"h1": (22, "hebo"), "h2": (15, "hebo"), "p": (11, "helv")}
    for kind, text in blocks:
        size, font = styles[kind]
        lines = max(1, int(len(text) * size * 0.5 / 460) + 1)
        height = lines * size * 1.45 + 10
        if y + height > 760:
            page, y = doc.new_page(), 72.0
        page.insert_textbox(pymupdf.Rect(72, y, 540, y + height), text, fontsize=size, fontname=font)
        y += height + 6
    data = doc.tobytes()
    doc.close()
    return data


# --------------------------------------------------------------------------- OpenDocument
_NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
)


def _odf(mimetype: str, body: str) -> bytes:
    content = f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {_NS}><office:body>{body}</office:body></office:document-content>'
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mimetype}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), mimetype, compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/manifest.xml", manifest, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def build_odt() -> bytes:
    def h(level: int, text: str) -> str:
        return f'<text:h text:outline-level="{level}">{escape(text)}</text:h>'

    def p(text: str) -> str:
        return f"<text:p>{escape(text)}</text:p>"

    body = (
        "<office:text>"
        + h(1, "Troubleshooting Guide")
        + h(2, "The Hub shows a solid red light")
        + p("A solid red LED means the Hub has no internet connection. Check that your router is online, then restart the Hub by unplugging it for 10 seconds.")
        + h(2, "Which Wi-Fi networks are supported")
        + p("Lumio devices connect to 2.4 GHz Wi-Fi networks only. 5 GHz networks are not supported.")
        + h(2, "How to factory reset the Hub")
        + p("Hold the button on the back of the Hub for 10 seconds until the LED flashes white three times. This removes all paired devices.")
        + h(2, "A Lumio Bulb does not respond")
        + p("Switch the bulb off and on three times in a row to put it back into pairing mode, then add it again in the app.")
        + "</office:text>"
    )
    return _odf("application/vnd.oasis.opendocument.text", body)


def build_ods() -> bytes:
    def row(*cells: str) -> str:
        return "<table:table-row>" + "".join(
            f'<table:table-cell office:value-type="string"><text:p>{escape(c)}</text:p></table:table-cell>' for c in cells
        ) + "</table:table-row>"

    body = (
        "<office:spreadsheet>"
        '<table:table table:name="Compatibility">'
        + row("Platform", "Supported", "Notes")
        + row("Amazon Alexa", "Yes", "Voice control for all devices")
        + row("Google Home", "Yes", "Voice control for all devices")
        + row("Apple HomeKit", "Hub only", "Requires the Lumio Hub")
        + row("IFTTT", "No", "Not supported")
        + "</table:table></office:spreadsheet>"
    )
    return _odf("application/vnd.oasis.opendocument.spreadsheet", body)


def build_odp() -> bytes:
    def page(name: str, *lines: str) -> str:
        paragraphs = "".join(f"<text:p>{escape(line)}</text:p>" for line in lines)
        return f'<draw:page draw:name="{escape(name)}">{paragraphs}</draw:page>'

    body = (
        "<office:presentation>"
        + page("Scenes", "Scenes let you control several devices with one tap.", "Create a scene in the app under Scenes, then choose the devices and their settings.")
        + page("Schedules", "Schedules turn devices on or off at set times.", "You can repeat a schedule daily or on selected weekdays.")
        + page("Geofencing", "Geofencing runs a scene when you arrive home or leave.", "Location permission is required for the Lumio app.")
        + "</office:presentation>"
    )
    return _odf("application/vnd.oasis.opendocument.presentation", body)


# --------------------------------------------------------------------------- RTF
SUPPORT_RTF = (
    r"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}"
    r"\b Support Hours\b0\par\par "
    r"Live chat and phone support are available from 8 am to 8 pm Eastern Time, Monday to Friday.\par\par "
    r"Premium plan customers also get 24/7 chat support.\par\par "
    r"We reply to emails within 24 hours. Support is closed on public holidays.\par}"
)


def main() -> None:
    write("returns-policy.md", RETURNS)
    write("privacy-policy.txt", PRIVACY)
    write("shipping-faq.html", SHIPPING_HTML)
    write("holiday-promo-terms.csv", PROMO_CSV)
    write("lumio-care-plans.docx", build_docx())
    write("hub-setup-guide.pptx", build_pptx())
    write("device-price-list.xlsx", build_xlsx())
    write("warranty-policy.pdf", build_pdf())
    write("troubleshooting-guide.odt", build_odt())
    write("device-compatibility.ods", build_ods())
    write("app-features.odp", build_odp())
    write("support-hours.rtf", SUPPORT_RTF)
    write("customer/loyalty-program.md", LOYALTY)
    write("internal/agent-refund-playbook.md", REFUND_PLAYBOOK)
    print(f"wrote {sum(1 for p in OUT.rglob('*') if p.is_file())} files to {OUT}")


if __name__ == "__main__":
    main()
