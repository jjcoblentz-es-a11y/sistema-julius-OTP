"""Reportes administrativos: consultas parametrizadas, snapshots y exportación."""
import csv
import io
import json
from datetime import date, datetime
from decimal import Decimal
from xml.sax.saxutils import escape
from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, LongTable, TableStyle
from database import conectar_db
from security import current_user, require, audit

router = APIRouter(prefix='/api/v1/reportes')
# Las consultas y permisos son constantes, no SQL proporcionado por el cliente.
SPEC = {
 'venta': ('ventas','Ventas', [('id','Venta'),('fecha','Fecha (Perú)'),('tercero','Cliente'),('almacen','Almacén'),('referencia','Pago'),('estado','Estado'),('total','Total (S/)')], """SELECT v.idventa AS id, to_char(v.fecha_venta AT TIME ZONE 'America/Lima','YYYY-MM-DD HH24:MI') AS fecha,
 concat_ws(' ',c.nombre,c.apellido) AS tercero,a.nombre_almacen AS almacen,v.metodo_pago AS referencia,v.estado,v.total
 FROM venta v LEFT JOIN cliente c USING(idcliente) LEFT JOIN almacen a USING(idalmacen)
 WHERE (v.fecha_venta AT TIME ZONE 'America/Lima')::date BETWEEN %s AND %s ORDER BY v.fecha_venta DESC, v.idventa DESC LIMIT 5001"""),
 'compra': ('compras','Compras', [('id','Compra'),('fecha','Fecha (Perú)'),('tercero','Proveedor'),('almacen','Almacén'),('referencia','Factura'),('estado','Estado'),('total','Total (S/)')], """SELECT v.idcompra AS id,to_char(v.fecha_compra AT TIME ZONE 'America/Lima','YYYY-MM-DD HH24:MI') AS fecha,
 p.razon_social AS tercero,a.nombre_almacen AS almacen,v.numero_factura AS referencia,v.estado,v.total
 FROM compra v LEFT JOIN proveedor p USING(idproveedor) LEFT JOIN almacen a USING(idalmacen)
 WHERE (v.fecha_compra AT TIME ZONE 'America/Lima')::date BETWEEN %s AND %s ORDER BY v.fecha_compra DESC, v.idcompra DESC LIMIT 5001"""),
 'proveedor': ('compras','Proveedores',[('id','ID'),('razon_social','Razón social'),('documento','Documento'),('telefono','Teléfono'),('correo','Correo'),('direccion','Dirección'),('estado','Estado')],"""SELECT idproveedor AS id,razon_social,documento,telefono,correo,direccion,CASE WHEN estado IS TRUE THEN 'Activo' ELSE 'Inactivo' END AS estado FROM proveedor ORDER BY razon_social,idproveedor LIMIT 5001"""),
 'inventario': ('inventario','Inventario y existencias',[('codigo','Código'),('producto','Producto'),('almacen','Almacén'),('unidad','Unidad'),('stock_actual','Existencias'),('stock_minimo','Mínimo'),('stock_maximo','Máximo'),('estado','Situación')],"""SELECT p.codigo_producto AS codigo,p.nombre_producto AS producto,a.nombre_almacen AS almacen,p.unidad_medida AS unidad,i.stock_actual,i.stock_minimo,i.stock_maximo,
 CASE WHEN coalesce(i.stock_actual,0)<=0 THEN 'Agotado' WHEN i.stock_actual<=i.stock_minimo THEN 'Stock bajo' WHEN i.stock_maximo IS NOT NULL AND i.stock_actual>i.stock_maximo THEN 'Sobre máximo' ELSE 'Normal' END AS estado
 FROM inventario i JOIN producto p USING(idproducto) JOIN almacen a USING(idalmacen) ORDER BY p.nombre_producto,a.nombre_almacen,i.idinventario LIMIT 5001""")
}

class Filtros(BaseModel):
    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    estado: str = 'todos'


def autorizacion(user, tipo):
    if tipo not in SPEC:
        raise HTTPException(404,'Tipo de reporte inexistente.')
    require(user,'reportes')
    require(user,SPEC[tipo][0])


def serializar(value):
    if isinstance(value, (date,datetime)): return value.isoformat()
    if isinstance(value, Decimal): return str(value)
    raise TypeError(type(value).__name__)


def snapshot(tipo, filas, filtros):
    rows = json.loads(json.dumps(filas,default=serializar,ensure_ascii=False))
    resumen = {'registros':len(rows)}
    if tipo in ('venta','compra'):
        validas = [r for r in rows if r['estado']=='Registrada']
        resumen.update(registradas=len(validas),anuladas=sum(r['estado']=='Anulada' for r in rows),total_vigente=str(sum((Decimal(r['total'] or 0) for r in validas),Decimal('0.00'))))
    if tipo=='proveedor': resumen.update(activos=sum(r['estado']=='Activo' for r in rows),inactivos=sum(r['estado']=='Inactivo' for r in rows))
    if tipo=='inventario': resumen.update(agotados=sum(r['estado']=='Agotado' for r in rows),stock_bajo=sum(r['estado']=='Stock bajo' for r in rows))
    return {'titulo':SPEC[tipo][1],'columnas':SPEC[tipo][2],'filas':rows,'resumen':resumen,'filtros':filtros}


@router.post('/{tipo}')
def generar(tipo:str, filtros:Filtros, user=Depends(current_user)):
    autorizacion(user,tipo)
    fechas=tipo in ('venta','compra')
    if fechas:
        if not filtros.fecha_inicio or not filtros.fecha_fin or filtros.fecha_inicio>filtros.fecha_fin:
            raise HTTPException(422,'Selecciona un intervalo de fechas válido.')
        if filtros.estado not in ('todos','Registrada','Anulada'):
            raise HTTPException(422,'Estado de operación inválido.')
    elif filtros.fecha_inicio or filtros.fecha_fin or filtros.estado!='todos':
        raise HTTPException(422,'Este reporte corresponde al estado actual, sin filtro histórico.')
    values = json.loads(json.dumps(filtros.model_dump(),default=serializar))
    with conectar_db() as conn, conn.cursor() as cur:
        query=SPEC[tipo][3]
        params=(filtros.fecha_inicio,filtros.fecha_fin) if fechas else ()
        if fechas and filtros.estado!='todos':
            query=query.replace(' ORDER BY ', ' AND v.estado=%s ORDER BY ',1)
            params += (filtros.estado,)
        cur.execute(query,params)
        filas=cur.fetchall()
        if len(filas)>5000: raise HTTPException(422,'El reporte supera 5000 registros. Reduce el rango o solicita una exportación administrativa.')
        data=snapshot(tipo,filas,values)
        cur.execute('''INSERT INTO reporte(idusuario,tipo_reporte,fecha_inicio,fecha_fin,cantidad_registros,filtros,datos)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING idreporte,fecha_generacion''',
            (user['idusuario'],tipo,filtros.fecha_inicio,filtros.fecha_fin,len(filas),Jsonb(values),Jsonb(data)))
        meta=cur.fetchone()
        audit(cur,user['idusuario'],'GENERAR REPORTE','reporte',meta['idreporte'],tipo)
    return {**meta,'tipo_reporte':tipo,'datos':data}


@router.get('/{tipo}/historial')
def historial(tipo:str,user=Depends(current_user)):
    autorizacion(user,tipo)
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('''SELECT r.idreporte,r.fecha_generacion,r.fecha_inicio,r.fecha_fin,r.cantidad_registros,concat_ws(' ',u.nombre,u.apellido) AS usuario
            FROM reporte r JOIN usuario u USING(idusuario) WHERE r.tipo_reporte=%s ORDER BY r.idreporte DESC LIMIT 100''',(tipo,))
        return cur.fetchall()


def obtener(tipo, ident, user):
    autorizacion(user,tipo)
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('SELECT idreporte,tipo_reporte,fecha_generacion,datos FROM reporte WHERE idreporte=%s AND tipo_reporte=%s',(ident,tipo))
        row=cur.fetchone()
        if not row: raise HTTPException(404,'Reporte inexistente.')
        return row


@router.get('/{tipo}/{ident}')
def detalle(tipo:str,ident:int,user=Depends(current_user)):
    return obtener(tipo,ident,user)


def texto(value):
    return '—' if value is None else str(value)


def csv_seguro(value):
    s=texto(value)
    # Evitar ejecución de fórmulas cuando Excel abre el CSV.
    if s.lstrip().startswith(('=','+','-','@')) or s.startswith(('\t','\r','\n')): return "'"+s
    return s


def pdf_bytes(reporte):
    d=reporte['datos']; buf=io.BytesIO(); styles=getSampleStyleSheet()
    small=ParagraphStyle('Celda',fontName='Helvetica',fontSize=8,leading=11,wordWrap='CJK',textColor=colors.HexColor('#102B36'))
    header=ParagraphStyle('Cabecera',parent=small,fontName='Helvetica-Bold',textColor=colors.white)
    doc=SimpleDocTemplate(buf,pagesize=landscape(A4),leftMargin=30,rightMargin=30,topMargin=36,bottomMargin=36,title=f"Reporte {reporte['idreporte']}")
    f=d['filtros']; periodo=f"{f['fecha_inicio']} a {f['fecha_fin']} · Estado: {f['estado']}" if f.get('fecha_inicio') else 'Situación al momento de generar el reporte'
    story=[Paragraph('COMERCIAL JULIUS',styles['Heading2']),Paragraph(escape(f"Reporte de {d['titulo']} · RP-{reporte['idreporte']:06d}"),styles['Title']),Paragraph(escape(periodo),styles['Normal']),Paragraph(escape('Generado: '+str(reporte['fecha_generacion'])),styles['Normal']),Spacer(1,12)]
    resumen=' · '.join(k.replace('_',' ').capitalize()+': '+texto(v) for k,v in d['resumen'].items())
    story += [Paragraph(escape(resumen),styles['Normal']),Spacer(1,12)]
    cols=d['columnas']; table=[[Paragraph(escape(label),header) for _,label in cols]]
    for row in d['filas']: table.append([Paragraph(escape(texto(row.get(key))),small) for key,_ in cols])
    if len(table)==1: table.append([Paragraph('Sin registros',small)]+['']*(len(cols)-1))
    t=LongTable(table,colWidths=[(landscape(A4)[0]-72)/len(cols)]*len(cols),repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#102B36')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F0F5F5')]),('VALIGN',(0,0),(-1,-1),'TOP'),('BOTTOMPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),6)]));story.append(t)
    def pie(c,doc):
        c.setFont('Helvetica',8);c.setFillColor(colors.HexColor('#526A73'));c.drawString(30,20,'Comercial Julius · Reporte interno');c.drawRightString(landscape(A4)[0]-30,20,f'Página {doc.page}')
    doc.build(story,onFirstPage=pie,onLaterPages=pie)
    return buf.getvalue()


@router.get('/{tipo}/{ident}/exportar/{formato}')
def exportar(tipo:str,ident:int,formato:str,user=Depends(current_user)):
    row=obtener(tipo,ident,user); d=row['datos']; filename=f'reporte-{tipo}-{ident}'
    if formato=='pdf':
        return Response(pdf_bytes(row),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="{filename}.pdf"'})
    if formato=='csv':
        out=io.StringIO(); writer=csv.writer(out,delimiter=';');writer.writerow([label for _,label in d['columnas']]);writer.writerows([[csv_seguro(r.get(k)) for k,_ in d['columnas']] for r in d['filas']])
        return Response(out.getvalue().encode('utf-8-sig'),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="{filename}.csv"'})
    raise HTTPException(404,'Formato inexistente.')
