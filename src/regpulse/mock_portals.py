from __future__ import annotations

import io
from fastapi import APIRouter, Response
from fastapi.responses import HTMLResponse
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


class MockPortalState:
    """Controls Wave 1 (initial) vs Wave 2 (amendments/corrigenda + new notices) on simulated Indian portals."""

    def __init__(self) -> None:
        self.wave: int = 1

    def set_wave(self, wave: int) -> None:
        self.wave = wave


portal_state = MockPortalState()
router = APIRouter(prefix="/mock-portals", tags=["Mock Indian Portals"])


def _render_pdf(title: str, paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 56
    c.setFont("Helvetica-Bold", 12)
    for line in _wrap_text(title, 78):
        c.drawString(48, y, line)
        y -= 18
    y -= 8
    c.setFont("Helvetica", 10)
    for para in paragraphs:
        for line in _wrap_text(para, 88):
            if y < 60:
                c.showPage()
                c.setFont("Helvetica", 10)
                y = height - 56
            c.drawString(48, y, line)
            y -= 14
        y -= 8
    c.showPage()
    c.save()
    return buf.getvalue()


def _wrap_text(text: str, max_chars: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        if sum(len(x) for x in cur) + len(cur) + len(w) > max_chars:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines or [""]


# ----------------------------------------------------------------------
# 1. SEBI Mock Portal (JS-rendered table like sebi.gov.in)
# ----------------------------------------------------------------------
@router.get("/sebi", response_class=HTMLResponse)
async def mock_sebi_portal(ssr: int = 0) -> str:
    row_2026_142 = (
        """
        <tr>
            <td>01 Dec 2026</td>
            <td><a href="/mock-portals/sebi/cir-2026-142.pdf">Corrigendum: Margin Collection and T+1 Settlement Reporting Timeline Extension (SEBI/HO/MRD/PoD-2/CIR/P/2026/142)</a></td>
            <td>MRD</td>
        </tr>
        """
        if portal_state.wave >= 2
        else """
      <tr>
        <td>28 Nov 2026</td>
        <td><a href="/mock-portals/sebi/cir-2026-142.pdf">Margin Collection and T+1 Settlement Reporting for Stock Brokers (SEBI/HO/MRD/PoD-2/CIR/P/2026/142)</a></td>
        <td>MRD</td>
      </tr>
      """
    )
    table_html = f"""
  <table id="sample_1" class="table">
    <thead><tr><th>Date</th><th>Title</th><th>Department</th></tr></thead>
    <tbody>
      {row_2026_142}
      <tr>
        <td>27 Nov 2026</td>
        <td><a href="/mock-portals/sebi/cir-2026-142.pdf?utm_source=mirror">Mirror Copy: Margin Collection and T+1 Settlement Reporting (SEBI/HO/MRD/PoD-2/CIR/P/2026/142)</a></td>
        <td>MRD</td>
      </tr>
      <tr>
        <td>25 Nov 2026</td>
        <td><a href="/mock-portals/sebi/order-2026-89.pdf">Adjudication Order in the matter of Apex Finvest Brokers Pvt Ltd (Order/BM/2026-27/89)</a></td>
        <td>EAD</td>
      </tr>
    </tbody>
  </table>"""
    if ssr:
        return f"<!DOCTYPE html><html><head><title>SEBI | Circulars & Orders</title></head><body>{table_html}</body></html>"
    return f"""<!DOCTYPE html>
<html>
<head><title>SEBI | Circulars & Orders</title></head>
<body>
<h2>Securities and Exchange Board of India — Circulars & Orders</h2>
<div id="table-mount">Loading SEBI table...</div>
<script>
setTimeout(function() {{
  document.getElementById("table-mount").innerHTML = `{table_html}`;
}}, 60);
</script>
</body>
</html>"""


@router.get("/sebi/cir-2026-142.pdf")
async def mock_sebi_circular_pdf() -> Response:
    if portal_state.wave >= 2:
        pdf = _render_pdf(
            "CORRIGENDUM TO CIRCULAR SEBI/HO/MRD/PoD-2/CIR/P/2026/142",
            [
                "Circular No: SEBI/HO/MRD/PoD-2/CIR/P/2026/142 Dated: 01 Dec 2026",
                "Subject: Corrigendum - Margin Collection and T+1 Settlement Reporting for Stock Brokers and Clearing Members.",
                "1. In partial modification of Regulation 4.2 of the earlier circular dated 28 Nov 2026, the compliance deadline is extended till 31 Dec 2026.",
                "2. All Stock Brokers and Clearing Members shall submit daily client-level peak margin shortfall files to clearing corporations.",
                "3. Penalty for non-reporting after the revised deadline shall attract Rs. 1,00,000 per day under Section 15HB of the SEBI Act, 1992.",
                "4. This corrigendum comes into force with immediate effect.",
            ],
        )
    else:
        pdf = _render_pdf(
            "CIRCULAR SEBI/HO/MRD/PoD-2/CIR/P/2026/142",
            [
                "Circular No: SEBI/HO/MRD/PoD-2/CIR/P/2026/142 Dated: 28 Nov 2026",
                "Subject: Margin Collection and T+1 Settlement Reporting for Stock Brokers and Clearing Members.",
                "1. Under Regulation 4.2, all Stock Brokers and Clearing Members must validate upfront client margin before order execution.",
                "2. Compliance deadline is 15 Dec 2026 for upgraded back-office API integration.",
                "3. Non-compliance shall attract penalty of Rs. 50,000 per instance under SEBI rules.",
            ],
        )
    return Response(content=pdf, media_type="application/pdf")


@router.get("/sebi/order-2026-89.pdf")
async def mock_sebi_order_pdf() -> Response:
    pdf = _render_pdf(
        "ADJUDICATION ORDER Order/BM/2026-27/89",
        [
            "Order Ref: Order/BM/2026-27/89 Dated: 25 Nov 2026",
            "Before the Adjudicating Officer, Securities and Exchange Board of India.",
            "In the matter of Apex Finvest Brokers Pvt Ltd for violation of SEBI Stock Brokers Regulations and KYC/AML norms.",
            "Penalty imposed: Rs. 25,00,000 (Rs. 25 lakh) payable within 45 days under Section 15HA and Section 15HB.",
            "Stock Brokers and Depository Participants are reminded to maintain quarterly client bank reconciliation.",
        ],
    )
    return Response(content=pdf, media_type="application/pdf")


# ----------------------------------------------------------------------
# 2. RBI Mock Portal (ASP.NET style tablebg)
# ----------------------------------------------------------------------
@router.get("/rbi", response_class=HTMLResponse)
async def mock_rbi_portal() -> str:
    return """<!DOCTYPE html>
<html>
<head><title>Reserve Bank of India - Notifications</title></head>
<body>
<table class="tablebg">
  <tr><td class="tableheader" colspan="2">29 Nov 2026</td></tr>
  <tr>
    <td><a class="link2" href="/mock-portals/rbi/dor-2026-19.pdf">RBI/2026-27/19 DOR.FIN.REC.19/2026 — Master Direction Amendment on NBFC Peer-to-Peer & Digital Lending Disclosure</a></td>
    <td><a href="/mock-portals/rbi/dor-2026-19.pdf">PDF</a></td>
  </tr>
</table>
</body>
</html>"""


@router.get("/rbi/dor-2026-19.pdf")
async def mock_rbi_pdf() -> Response:
    pdf = _render_pdf(
        "RBI/2026-27/19 DOR.FIN.REC.19/2026",
        [
            "Circular Ref: RBI/2026-27/19 Dated: 29 Nov 2026",
            "Addressed to all Scheduled Commercial Banks and NBFCs.",
            "Clause 6.4 of Master Direction on Digital Lending is amended with effect from 01 Jan 2027.",
            "All NBFCs must ensure Key Fact Statement (KFS) APR disclosures and statutory auditor certification on or before 15 Jan 2027.",
            "Failure to comply may invite supervisory penalty under Section 58B of the RBI Act.",
        ],
    )
    return Response(content=pdf, media_type="application/pdf")


# ----------------------------------------------------------------------
# 3. GST / CBIC Mock Portal
# ----------------------------------------------------------------------
@router.get("/gst", response_class=HTMLResponse)
async def mock_gst_portal() -> str:
    wave2_row = ""
    if portal_state.wave >= 2:
        wave2_row = """
        <tr>
          <td>01-12-2026</td>
          <td>Notification No. 25/2026-Central Tax</td>
          <td><a href="/mock-portals/gst/notif-25-2026.pdf">GSTR-2B IMS Mandatory Invoice Action & ITC Reversal Rules (Notification No. 25/2026-Central Tax)</a></td>
        </tr>
        """
    return f"""<!DOCTYPE html>
<html>
<head><title>CBIC GST Portal - Central Tax Notifications</title></head>
<body>
<table class="notification-list">
  <tr><th>Date</th><th>Notification No</th><th>Description</th></tr>
  {wave2_row}
  <tr>
    <td>26-11-2026</td>
    <td>Notification No. 24/2026-Central Tax</td>
    <td><a href="/mock-portals/gst/notif-24-2026.pdf">E-Invoicing Threshold & GSTR-3B Late Fee Waiver Scheme (Notification No. 24/2026-Central Tax)</a></td>
  </tr>
</table>
</body>
</html>"""


@router.get("/gst/notif-24-2026.pdf")
async def mock_gst_24_pdf() -> Response:
    pdf = _render_pdf(
        "Notification No. 24/2026-Central Tax",
        [
            "Ministry of Finance (CBIC) Notification No. 24/2026-Central Tax Dated: 26-11-2026",
            "In exercise of powers under Section 148 of the CGST Act, registered persons with aggregate turnover exceeding Rs. 3 Crore shall generate e-invoices effective from 01 Apr 2027.",
            "Taxpayers and E-Commerce Operators must reconcile GSTR-2B discrepancies; late fee waiver applications must be filed on or before 31 Jan 2027.",
        ],
    )
    return Response(content=pdf, media_type="application/pdf")


@router.get("/gst/notif-25-2026.pdf")
async def mock_gst_25_pdf() -> Response:
    pdf = _render_pdf(
        "Notification No. 25/2026-Central Tax",
        [
            "Ministry of Finance (CBIC) Notification No. 25/2026-Central Tax Dated: 01-12-2026",
            "Mandatory Invoice Management System (IMS) acceptance/rejection before filing GSTR-3B comes into force with immediate effect.",
            "Registered persons claiming excess ITC shall face interest @ 18% p.a. and penalty under Rule 88D.",
            "Chartered Accountants and tax practitioners should verify client GSTR-2B matches by 20 Dec 2026.",
        ],
    )
    return Response(content=pdf, media_type="application/pdf")


# ----------------------------------------------------------------------
# 4. Exchange Mock Portal (BSE / NSE)
# ----------------------------------------------------------------------
@router.get("/exchange", response_class=HTMLResponse)
async def mock_exchange_portal() -> str:
    return """<!DOCTYPE html>
<html>
<head><title>BSE Notices & Circulars</title></head>
<body>
<table class="filing-table">
  <tr class="filing-row">
    <td>28-11-2026</td>
    <td>Notice No. 20261128-41</td>
    <td><a href="/mock-portals/exchange/notice-20261128-41.pdf">Revision of Surveillance Framework & Additional Margin for SME Listed Companies (Notice No. 20261128-41)</a></td>
  </tr>
</table>
</body>
</html>"""


@router.get("/exchange/notice-20261128-41.pdf")
async def mock_exchange_pdf() -> Response:
    pdf = _render_pdf(
        "BSE Notice No. 20261128-41",
        [
            "Exchange Reference: Notice No. 20261128-41 Dated: 28-11-2026",
            "Trading Members and Stock Brokers are informed that Enhanced Surveillance Measure (ESM) Stage-II margin of 100% applies to listed companies in Annexure A effective from 02 Dec 2026.",
            "Members must configure RMS limits before market open.",
        ],
    )
    return Response(content=pdf, media_type="application/pdf")


# ----------------------------------------------------------------------
# 5. State Tender Mock Portal (GePNIC / eProcure style)
# ----------------------------------------------------------------------
@router.get("/tenders", response_class=HTMLResponse)
async def mock_tenders_portal() -> str:
    title = (
        "Corrigendum-I: Cloud Compliance Audit & GST Data Analytics Platform (2026_MHIT_90412)"
        if portal_state.wave >= 2
        else "Cloud Compliance Audit & GST Data Analytics Platform (2026_MHIT_90412)"
    )
    closing = "18-12-2026" if portal_state.wave >= 2 else "08-12-2026"
    return f"""<!DOCTYPE html>
<html>
<head><title>Maharashtra eTenders - GePNIC</title></head>
<body>
<table class="list_table">
  <tr><th>Closing Date</th><th>Tender ID</th><th>Title</th></tr>
  <tr class="even">
    <td>{closing}</td>
    <td>2026_MHIT_90412</td>
    <td><a href="/mock-portals/tenders/2026_MHIT_90412.pdf">{title}</a></td>
  </tr>
</table>
</body>
</html>"""


@router.get("/tenders/2026_MHIT_90412.pdf")
async def mock_tender_pdf() -> Response:
    if portal_state.wave >= 2:
        pdf = _render_pdf(
            "CORRIGENDUM-I TENDER ID 2026_MHIT_90412",
            [
                "Tender ID: 2026_MHIT_90412 Dated: 01-12-2026",
                "Department of Finance, Government of Maharashtra.",
                "Corrigendum: Bid submission end date is extended from 08-12-2026 to 18-12-2026.",
                "EMD requirement revised to Rs. 5,00,000 via e-BG for registered bidders and CA audit consortia.",
            ],
        )
    else:
        pdf = _render_pdf(
            "TENDER NIT 2026_MHIT_90412",
            [
                "Tender ID: 2026_MHIT_90412 Dated: 24-11-2026",
                "Department of Finance, Government of Maharashtra.",
                "Inviting bids for Cloud Compliance Audit & GST Data Analytics Platform.",
                "Bid submission end date: 08-12-2026. EMD: Rs. 7,50,000.",
            ],
        )
    return Response(content=pdf, media_type="application/pdf")


def get_mock_url_overrides(base_url: str) -> dict:
    from regpulse.models import RegulatorSource

    root = base_url.rstrip("/")
    return {
        RegulatorSource.SEBI: f"{root}/mock-portals/sebi",
        RegulatorSource.RBI: f"{root}/mock-portals/rbi",
        RegulatorSource.GST: f"{root}/mock-portals/gst",
        RegulatorSource.EXCHANGE: f"{root}/mock-portals/exchange",
        RegulatorSource.TENDER: f"{root}/mock-portals/tenders",
    }
