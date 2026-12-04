from datetime import timezone, timedelta
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

INK = colors.HexColor('#102B36')
TEAL = colors.HexColor('#087F79')
MINT = colors.HexColor('#A7EBCF')
GRAY = colors.HexColor('#526A73')
LINE = colors.HexColor('#DCE7E8')
PALE = colors.HexColor('#F1F7F6')


def generar_comprobante(venta, detalles):
    buffer = BytesIO()
    numero = f"CV-{venta['idventa']:06d}"
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=38, rightMargin=38,
                            topMargin=36, bottomMargin=48, title=f'Comprobante {numero}',
                            author='Comercial Julius')
    width = doc.width
    base = ParagraphStyle('Base', fontName='Helvetica', fontSize=9, leading=13,
                          textColor=INK, splitLongWords=True)
    small = ParagraphStyle('Small', parent=base, fontSize=8, leading=11, textColor=GRAY)
    title = ParagraphStyle('Title', parent=base, fontName='Helvetica-Bold', fontSize=23, leading=27)
    right = ParagraphStyle('Right', parent=base, alignment=TA_RIGHT, fontSize=8, leading=11)
    white = ParagraphStyle('White', parent=base, fontName='Helvetica-Bold', textColor=colors.white, fontSize=9)
    total_style = ParagraphStyle('Total', parent=white, fontSize=15, leading=20, alignment=TA_RIGHT)
    brand = ParagraphStyle('Brand', parent=base, fontName='Helvetica-Bold', fontSize=15, leading=18)

    def txt(value, style=base):
        return Paragraph(escape(str(value if value is not None and value != '' else '—')), style)

    def money(value):
        return f"{Decimal(str(value or 0)):,.2f}"

    def field(label, value):
        return [txt(label.upper(), small), txt(value)]

    date = venta.get('fecha_venta')
    if date:
        if date.tzinfo is not None:
            date = date.astimezone(timezone(timedelta(hours=-5)))
        date = date.strftime('%d/%m/%Y %H:%M') + ' (Perú)'
    anulada = venta.get("estado") == "Anulada"
    story = []
    logo = Table([[txt('J', ParagraphStyle('Logo', parent=brand, fontSize=24, leading=30))]], colWidths=[45], rowHeights=[45])
    logo.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),MINT),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),15)]))
    header = Table([[logo, [txt('COMERCIAL JULIUS', brand), txt('Venta de productos plásticos', small)], [txt('COMPROBANTE INTERNO', small), txt(numero, brand)]]], colWidths=[54,width-210,156])
    header.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0),('BOTTOMPADDING',(0,0),(-1,-1),14),('LINEBELOW',(0,0),(-1,-1),1,LINE)]))
    story.extend([header, Spacer(1,20), txt('Comprobante de venta',title), Spacer(1,12)])
    if anulada:
        red = colors.HexColor('#A52A25')
        warning = ParagraphStyle('Cancelled', parent=brand, textColor=red, fontSize=17, leading=22)
        story.extend([txt('ANULADO — SIN EFECTO COMERCIAL', warning),
                      txt('Motivo: ' + str((venta.get('anulacion') or {}).get('motivo') or 'No disponible')), Spacer(1,12)])
    info = Table([[field('Cliente',venta.get('cliente')), field('Documento',venta.get('documento'))], [field('Fecha de venta',date),field('Vendedor',venta.get('vendedor'))], [field('Almacén',venta.get('nombre_almacen')),field('Método de pago',venta.get('metodo_pago'))], [field('Estado',venta.get('estado')),field('Moneda','PEN · Sol peruano')]], colWidths=[width/2]*2)
    info.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),PALE),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),10),('RIGHTPADDING',(0,0),(-1,-1),10),('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7)]))
    story.extend([info,Spacer(1,20)])
    rows = [[txt(x,white) for x in ['Producto','Cant.','Precio (S/)','Desc. (S/)','Importe (S/)']]]
    for item in detalles:
        rows.append([txt(item.get('nombre_producto')),txt(item.get('cantidad'),right),txt(money(item.get('precio_unitario')),right),txt(money(item.get('descuento')),right),txt(money(item.get('subtotal')),right)])
    table = Table(rows,colWidths=[width-310,53,83,83,91],repeatRows=1,hAlign='LEFT')
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),INK),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,PALE]),('LINEBELOW',(0,1),(-1,-1),.4,LINE),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8)]))
    story.extend([table,Spacer(1,16)])
    subtotal=sum((Decimal(str(d.get('precio_unitario') or 0))*Decimal(str(d.get('cantidad') or 0)) for d in detalles),Decimal(0))
    descuento=sum((Decimal(str(d.get('descuento') or 0)) for d in detalles),Decimal(0))
    totals=Table([[txt('Subtotal'),txt('S/ '+money(subtotal),right)],[txt('Descuento'),txt('S/ '+money(descuento),right)],[txt('TOTAL ORIGINAL' if anulada else 'TOTAL',white),txt('S/ '+money(venta.get('total')),total_style)]],colWidths=[width-190,190])
    totals.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8),('BACKGROUND',(0,2),(-1,2),TEAL)]))
    story.extend([totals,Spacer(1,18),txt('Operación anulada' if anulada else '¡Gracias por su compra!',brand),Spacer(1,6),txt('Comprobante interno sin validez tributaria. No sustituye una factura ni una boleta electrónica.',small)])

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.line(38,35,A4[0]-38,35)
        canvas.setFillColor(GRAY)
        canvas.setFont('Helvetica',8)
        canvas.drawString(38,22,f'COMERCIAL JULIUS · {numero} · ' + ('ANULADO' if anulada else 'Documento interno'))
        canvas.drawRightString(A4[0]-38,22,f'Página {doc.page}')
        canvas.restoreState()

    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return buffer.getvalue()
