from pathlib import Path
from decimal import Decimal, InvalidOperation
import os
import logging
import psycopg
from psycopg import sql
from fastapi import FastAPI, HTTPException, Depends, Request, Response, Body
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from database import conectar_db
from security import COOKIE, current_user, require, audit, hash_password, verify_password, issue_token
from config import RESOURCES, PERMISSIONS
from comprobante import generar_comprobante
from reportes import router as reportes_router

app = FastAPI(title='Comercial Julius V2', version='2.0.0')
FRONTEND = Path(__file__).resolve().parent.parent / 'frontend'
app.mount('/static', StaticFiles(directory=FRONTEND), name='static')
app.include_router(reportes_router)

@app.exception_handler(psycopg.Error)
async def db_error(request, exc):
    logging.getLogger('uvicorn.error').error('Error de base de datos: %s', exc.sqlstate)
    messages = {'23505':'El registro ya existe o está duplicado.', '23503':'La referencia no existe o el registro está en uso.', '23502':'Falta un dato obligatorio.', '23514':'Un dato incumple una restricción.', '22003':'Un valor numérico excede el rango permitido.'}
    return JSONResponse(status_code=409 if exc.sqlstate in messages else 503, content={'detail':messages.get(exc.sqlstate,'No se pudo completar la operación en la base de datos.')})

@app.middleware('http')
async def protect(request, call_next):
    if request.method in ('POST','PUT','PATCH','DELETE') and request.url.path.startswith('/api/'):
        # Solo peticiones JSON de la misma aplicación; bloquea formularios y orígenes externos.
        origin = request.headers.get('origin')
        allowed = os.getenv('APP_ORIGIN') or f'{request.url.scheme}://{request.headers.get("host", "")}'
        if origin and origin != allowed:
            return JSONResponse(status_code=403, content={'detail':'Origen no autorizado.'})
        if request.method != 'DELETE' and request.headers.get('content-type','').split(';')[0].strip() != 'application/json':
            return JSONResponse(status_code=415, content={'detail':'Se requiere JSON.'})
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response

@app.get('/')
def home():
    return FileResponse(FRONTEND / 'index.html')

@app.post('/api/v1/auth/login')
def login(response: Response, data: dict = Body(...)):
    email, password = data.get('correo'), data.get('password')
    if not isinstance(email,str) or not isinstance(password,str):
        raise HTTPException(400,'Ingresa correo y contraseña.')
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('''SELECT u.idusuario,u.password_hash FROM usuario u JOIN rol r ON r.idrol=u.idrol
                       WHERE lower(u.correo)=%s AND u.estado IS TRUE AND r.estado IS TRUE''',(email.strip().lower(),))
        user = cur.fetchone()
        if not user or not verify_password(password,user['password_hash']):
            raise HTTPException(401,'Correo o contraseña incorrectos.')
        token = issue_token(user['idusuario'])
        audit(cur,user['idusuario'],'LOGIN','usuario',user['idusuario'],'Inicio de sesión')
    response.set_cookie(COOKIE,token,httponly=True,samesite='strict',secure=os.getenv('COOKIE_SECURE','false').lower()=='true',max_age=28800,path='/')
    return {'ok':True}

@app.post('/api/v1/auth/logout')
def logout(response: Response):
    response.delete_cookie(COOKIE,path='/',httponly=True,samesite='strict',secure=os.getenv('COOKIE_SECURE','false').lower()=='true')
    return {'ok':True}

@app.get('/api/v1/auth/me')
def me(user=Depends(current_user)):
    return user

@app.get('/api/v1/conexion')
def connection(user=Depends(current_user)):
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('SELECT 1')
    return {'estado':'conectado'}

@app.get('/api/v1/dashboard')
def dashboard(user=Depends(current_user)):
    data = {}
    with conectar_db() as conn, conn.cursor() as cur:
        for key, permission, statement in [
            ('productos','inventario','SELECT count(*) AS n FROM producto WHERE estado IS TRUE'),
            ('stock_bajo','inventario','SELECT count(*) AS n FROM inventario WHERE stock_actual <= stock_minimo'),
            ('usuarios','seguridad','SELECT count(*) AS n FROM usuario WHERE estado IS TRUE'),
            ('clientes','ventas','SELECT count(*) AS n FROM cliente WHERE estado IS TRUE'),
            ('ventas','ventas',"SELECT count(*) AS n FROM venta WHERE fecha_venta >= date_trunc('day',now()) AND estado='Registrada'"),
            ('total_ventas','ventas',"SELECT coalesce(sum(total),0) AS n FROM venta WHERE fecha_venta >= date_trunc('day',now()) AND estado='Registrada'"),
            ('compras','compras',"SELECT count(*) AS n FROM compra WHERE fecha_compra >= date_trunc('day',now()) AND estado='Registrada'")]:
            if permission in user['permisos']:
                cur.execute(statement); data[key]=cur.fetchone()['n']
        recent=[]
        if 'ventas' in user['permisos']:
            cur.execute("SELECT idventa AS id, 'Venta' AS tipo, fecha_venta AS fecha,total FROM venta WHERE estado='Registrada' ORDER BY fecha_venta DESC NULLS LAST LIMIT 5")
            recent+=cur.fetchall()
        if 'compras' in user['permisos']:
            cur.execute("SELECT idcompra AS id, 'Compra' AS tipo, fecha_compra AS fecha,total FROM compra WHERE estado='Registrada' ORDER BY fecha_compra DESC NULLS LAST LIMIT 5")
            recent+=cur.fetchall()
        data['recientes']=sorted(recent,key=lambda r:str(r['fecha'] or ''),reverse=True)[:8]
    return data


def resource(name):
    if name not in RESOURCES:
        raise HTTPException(404,'Módulo no encontrado.')
    return RESOURCES[name]


def typed(value, rule, field):
    kind, required, limit = rule
    if value is None or value == '':
        if required: raise HTTPException(422,f'{field}: dato obligatorio.')
        return None
    try:
        if kind == 'str':
            if not isinstance(value,str): raise ValueError()
            value=value.strip()
            if (required and not value) or len(value)>limit: raise ValueError()
            if field=='correo' and value and '@' not in value: raise ValueError()
            return value or None
        if kind == 'bool':
            if not isinstance(value,bool): raise ValueError()
            return value
        if kind in ('id','int'):
            if isinstance(value,bool): raise ValueError()
            number=Decimal(str(value))
            if not number.is_finite() or number != number.to_integral_value() or not (1 if kind=='id' else 0)<=number<=2147483647: raise ValueError()
            return int(number)
        if kind=='money':
            number=Decimal(str(value))
            if not number.is_finite() or number<0 or number>Decimal('9999999999.99') or number != number.quantize(Decimal('.01')): raise ValueError()
            return number
    except (ValueError,TypeError,InvalidOperation):
        raise HTTPException(422,f'{field}: valor inválido.')
    raise HTTPException(422,f'{field}: tipo inválido.')


def clean(name, data, creating):
    pk, permission, rules=resource(name)
    out={}
    for field,rule in rules.items():
        if field in data:
            out[field]=typed(data[field],rule,field)
            if field=='estado' and out[field] is None: raise HTTPException(422,'Estado inválido.')
        elif rule[1]:
            raise HTTPException(422,f'{field}: dato obligatorio.')
    if name=='usuario':
        out['correo']=out['correo'].lower()
        if creating or data.get('password'):
            try: out['password_hash']=hash_password(data.get('password'))
            except ValueError as exc: raise HTTPException(422,str(exc))
    if name=='inventario' and out.get('stock_maximo') is not None and out['stock_maximo']<out['stock_minimo']:
        raise HTTPException(422,'El stock máximo no puede ser menor al mínimo.')
    return out

CATALOGS = {
 'rol':('idrol','nombre_rol',{'seguridad'}), 'funciones':('idfuncion','nombre_funcion',{'seguridad'}),
 'categoria':('idcategoria','nombre_categoria',{'inventario'}), 'producto':('idproducto','nombre_producto',{'inventario','compras','ventas'}),
 'almacen':('idalmacen','nombre_almacen',{'inventario','compras','ventas'}), 'cliente':('idcliente','nombre',{'ventas'}), 'proveedor':('idproveedor','razon_social',{'compras'}),
}

@app.get('/api/v1/catalogos/{name}')
def catalog(name: str,user=Depends(current_user)):
    if name not in CATALOGS: raise HTTPException(404,'Catálogo inexistente.')
    pk,label,allowed=CATALOGS[name]
    if not allowed.intersection(user['permisos']): raise HTTPException(403,'Sin permiso.')
    extras = sql.SQL(', precio_venta') if name=='producto' else sql.SQL('')
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT {} AS id, {} AS nombre, estado {} FROM {} ORDER BY {}').format(sql.Identifier(pk),sql.Identifier(label),extras,sql.Identifier(name),sql.Identifier(label)))
        return cur.fetchall()

@app.get('/api/v1/registros/{name}')
def records(name: str,user=Depends(current_user)):
    if name=='bitacora':
        require(user,'seguridad')
        statement=sql.SQL('SELECT b.idbitacora,b.idusuario,u.correo AS usuario,b.accion,b.tabla_afectada,b.idregistro_afectado,b.descripcion,b.fecha_hora FROM bitacora b LEFT JOIN usuario u USING(idusuario) ORDER BY b.idbitacora DESC LIMIT 500')
    elif name=='rolfuncion':
        require(user,'seguridad'); statement=sql.SQL('SELECT rf.idrol,r.nombre_rol,rf.idfuncion,f.nombre_funcion,rf.estado FROM rolfuncion rf JOIN rol r USING(idrol) JOIN funciones f USING(idfuncion) ORDER BY rf.idrol,rf.idfuncion')
    else:
        pk,permission,rules=resource(name); require(user,permission)
        columns=[pk,*rules]
        if name=='usuario': columns+=['fecha_registro']
        if name=='inventario': columns+=['fecha_actualizacion']
        statement=sql.SQL('SELECT {} FROM {} ORDER BY {} DESC LIMIT 500').format(sql.SQL(',').join(map(sql.Identifier,columns)),sql.Identifier(name),sql.Identifier(pk))
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute(statement); return cur.fetchall()

@app.post('/api/v1/registros/rolfuncion')
def set_permission(data:dict,user=Depends(current_user)):
    require(user,'seguridad')
    rid=typed(data.get('idrol'),('id',True,None),'idrol'); fid=typed(data.get('idfuncion'),('id',True,None),'idfuncion')
    active=data.get('estado',True)
    if not isinstance(active,bool): raise HTTPException(422,'Estado inválido.')
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('SELECT nombre_funcion FROM funciones WHERE idfuncion=%s',(fid,)); fn=cur.fetchone()
        if rid==user['idrol'] and fn and fn['nombre_funcion']=='seguridad' and not active: raise HTTPException(409,'No puedes retirar tu propio permiso de seguridad.')
        cur.execute('INSERT INTO rolfuncion(idrol,idfuncion,estado) VALUES (%s,%s,%s) ON CONFLICT(idrol,idfuncion) DO UPDATE SET estado=EXCLUDED.estado',(rid,fid,active))
        audit(cur,user['idusuario'],'ASIGNAR PERMISO','rolfuncion',rid,f'Función {fid}; activo: {active}')
    return {'ok':True}

@app.post('/api/v1/registros/{name}')
def create(name:str,data:dict,user=Depends(current_user)):
    pk,permission,rules=resource(name); require(user,permission); values=clean(name,data,True)
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) RETURNING {}').format(sql.Identifier(name),sql.SQL(',').join(map(sql.Identifier,values)),sql.SQL(',').join(sql.Placeholder() for _ in values),sql.Identifier(pk)),list(values.values()))
        ident=cur.fetchone()[pk]; audit(cur,user['idusuario'],'CREAR',name,ident)
    return {'id':ident}

@app.put('/api/v1/registros/{name}/{ident}')
def update(name:str,ident:int,data:dict,user=Depends(current_user)):
    pk,permission,rules=resource(name); require(user,permission); values=clean(name,data,False)
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT {} FROM {} WHERE {}=%s FOR UPDATE').format(sql.SQL(',').join(map(sql.Identifier,[pk,*rules])),sql.Identifier(name),sql.Identifier(pk)),(ident,)); old=cur.fetchone()
        if not old: raise HTTPException(404,'Registro inexistente.')
        if name=='usuario' and ident==user['idusuario'] and (values.get('estado') is False or values['idrol']!=user['idrol']): raise HTTPException(409,'No puedes desactivar tu cuenta ni cambiar tu propio rol.')
        if name=='rol' and ident==user['idrol'] and values.get('estado') is False: raise HTTPException(409,'No puedes desactivar tu propio rol.')
        if name=='funciones' and old['nombre_funcion'] in PERMISSIONS and (values['nombre_funcion']!=old['nombre_funcion'] or values.get('estado') is False): raise HTTPException(409,'Las funciones base no se pueden renombrar ni desactivar; administra su asignación por rol.')
        if name=='inventario':
            if old['idproducto']!=values['idproducto'] or old['idalmacen']!=values['idalmacen']: raise HTTPException(409,'No puedes cambiar el almacén o producto de una existencia.')
            expected=typed(data.get('stock_anterior'),('int',True,None),'stock_anterior')
            if expected!=old['stock_actual']: raise HTTPException(409,'El stock cambió. Actualiza la lista y vuelve a editar.')
            cur.execute('UPDATE inventario SET fecha_actualizacion=now() WHERE idinventario=%s',(ident,))
        cur.execute(sql.SQL('UPDATE {} SET {} WHERE {}=%s').format(sql.Identifier(name),sql.SQL(',').join(sql.SQL('{}=%s').format(sql.Identifier(k)) for k in values),sql.Identifier(pk)),[*values.values(),ident])
        description=f"Stock {old['stock_actual']} → {values['stock_actual']}" if name=='inventario' else None
        audit(cur,user['idusuario'],'EDITAR',name,ident,description)
    return {'ok':True}

# Cambios de estado y eliminación segura de catálogos.
DELETABLE = {'producto', 'categoria', 'almacen', 'cliente', 'proveedor'}

@app.patch('/api/v1/registros/{name}/{ident}/estado')
def change_state(name: str, ident: int, data: dict, user=Depends(current_user)):
    pk, permission, rules = resource(name)
    require(user, permission)
    if 'estado' not in rules:
        raise HTTPException(405, 'Este registro no admite desactivación.')
    active = data.get('estado')
    if not isinstance(active, bool):
        raise HTTPException(422, 'Estado inválido.')
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT * FROM {} WHERE {}=%s FOR UPDATE').format(sql.Identifier(name), sql.Identifier(pk)), (ident,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, 'Registro inexistente.')
        if not active:
            if name == 'usuario' and ident == user['idusuario']:
                raise HTTPException(409, 'No puedes desactivar tu propia cuenta.')
            if name == 'rol' and ident == user['idrol']:
                raise HTTPException(409, 'No puedes desactivar tu propio rol.')
            if name == 'funciones' and row['nombre_funcion'] in PERMISSIONS:
                raise HTTPException(409, 'Las funciones base no se pueden desactivar.')
        if row['estado'] is not active:
            cur.execute(sql.SQL('UPDATE {} SET estado=%s WHERE {}=%s').format(sql.Identifier(name), sql.Identifier(pk)), (active, ident))
            audit(cur, user['idusuario'], 'REACTIVAR' if active else 'DESACTIVAR', name, ident)
    return {'ok': True, 'estado': active}

@app.delete('/api/v1/registros/{name}/{ident}')
def delete_record(name: str, ident: int, user=Depends(current_user)):
    pk, permission, _ = resource(name)
    require(user, permission)
    require(user, 'seguridad')
    if name not in DELETABLE:
        raise HTTPException(405, 'Este registro no se puede eliminar definitivamente.')
    try:
        with conectar_db() as conn, conn.cursor() as cur:
            # FOR UPDATE y las FK impiden referencias concurrentes al registro eliminado.
            cur.execute(sql.SQL('SELECT {} FROM {} WHERE {}=%s FOR UPDATE').format(sql.Identifier(pk), sql.Identifier(name), sql.Identifier(pk)), (ident,))
            if not cur.fetchone():
                raise HTTPException(404, 'Registro inexistente.')
            cur.execute(sql.SQL('DELETE FROM {} WHERE {}=%s RETURNING {}').format(sql.Identifier(name), sql.Identifier(pk), sql.Identifier(pk)), (ident,))
            cur.fetchone()
            audit(cur, user['idusuario'], 'ELIMINAR', name, ident, 'Eliminación definitiva de registro sin referencias.')
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(409, 'El registro tiene inventario, movimientos u otras referencias. Desactívalo en lugar de eliminarlo.')
    return {'ok': True}

# Compras y ventas: cabecera, detalles y existencias en una única transacción.
TX = {'compra':('compras','proveedor','idproveedor','fecha_compra','numero_factura','precio_compra'), 'venta':('ventas','cliente','idcliente','fecha_venta','metodo_pago','precio_unitario')}

def tx_config(name):
    if name not in TX: raise HTTPException(404,'Operación inexistente.')
    return TX[name]

@app.get('/api/v1/operaciones/{name}')
def list_tx(name:str,user=Depends(current_user)):
    permission,party,partyid,date,extra,price=tx_config(name); require(user,permission)
    label='razon_social' if name=='compra' else 'nombre'
    with conectar_db() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT t.*,p.{} AS tercero,a.nombre_almacen,u.nombre AS usuario FROM {} t LEFT JOIN {} p USING({}) LEFT JOIN almacen a USING(idalmacen) LEFT JOIN usuario u USING(idusuario) ORDER BY t.{} DESC LIMIT 500').format(*map(sql.Identifier,[label,name,party,partyid,'id'+name])))
        return cur.fetchall()

@app.get('/api/v1/operaciones/{name}/{ident}')
def detail_tx(name:str,ident:int,user=Depends(current_user)):
    permission,*_=tx_config(name); require(user,permission)
    with conectar_db() as conn,conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT * FROM {} WHERE {}=%s').format(sql.Identifier(name),sql.Identifier('id'+name)),(ident,)); header=cur.fetchone()
        if not header: raise HTTPException(404,'Operación no encontrada.')
        cur.execute(sql.SQL('SELECT d.*,p.nombre_producto FROM {} d JOIN producto p USING(idproducto) WHERE {}=%s ORDER BY {}').format(sql.Identifier('detalle_'+name),sql.Identifier('id'+name),sql.Identifier('iddetalle_'+name)),(ident,))
        details = cur.fetchall()
        anulacion = cancellation_info(cur, name, ident) if header['estado'] == 'Anulada' else None
        return {'cabecera':header,'detalles':details,'anulacion':anulacion}

@app.post('/api/v1/operaciones/{name}')
def create_tx(name:str,data:dict,user=Depends(current_user)):
    permission,party,partyid,date,extra,price=tx_config(name); require(user,permission)
    pid=typed(data.get(partyid),('id',True,None),partyid); warehouse=typed(data.get('idalmacen'),('id',True,None),'idalmacen')
    extra_value=typed(data.get(extra),('str',True,30),extra)
    lines=data.get('detalles')
    if not isinstance(lines,list) or not 1<=len(lines)<=100: raise HTTPException(422,'Agrega entre 1 y 100 detalles.')
    items={}
    for row in lines:
        if not isinstance(row,dict): raise HTTPException(422,'Detalle inválido.')
        product=typed(row.get('idproducto'),('id',True,None),'idproducto')
        if product in items: raise HTTPException(422,'No repitas productos en una operación.')
        qty=typed(row.get('cantidad'),('id',True,None),'cantidad')
        unit=typed(row.get('precio'),('money',True,None),'precio')
        discount=typed(row.get('descuento',0),('money',True,None),'descuento') if name=='venta' else Decimal(0)
        subtotal=qty*unit-discount
        if subtotal<0: raise HTTPException(422,'El descuento supera el importe del detalle.')
        items[product]=(qty,unit,discount,subtotal)
    total=sum((x[3] for x in items.values()),Decimal(0))
    if total>Decimal('9999999999.99'): raise HTTPException(422,'Total demasiado grande.')
    with conectar_db() as conn,conn.cursor() as cur:
        for table,key,val in [(party,partyid,pid),('almacen','idalmacen',warehouse)]:
            cur.execute(sql.SQL('SELECT 1 FROM {} WHERE {}=%s AND estado IS TRUE FOR SHARE').format(sql.Identifier(table),sql.Identifier(key)),(val,))
            if not cur.fetchone(): raise HTTPException(422,f'{table}: registro inexistente o inactivo.')
        cur.execute(sql.SQL('INSERT INTO {} ({},idusuario,idalmacen,{},total,estado) VALUES (%s,%s,%s,%s,%s,%s) RETURNING {}').format(*map(sql.Identifier,[name,partyid,extra,'id'+name])),(pid,user['idusuario'],warehouse,extra_value,total,'Registrada')); ident=cur.fetchone()['id'+name]
        for product,(qty,unit,discount,subtotal) in sorted(items.items()):
            cur.execute('SELECT nombre_producto FROM producto WHERE idproducto=%s AND estado IS TRUE FOR SHARE',(product,)); p=cur.fetchone()
            if not p: raise HTTPException(422,'Producto inexistente o inactivo.')
            if name=='compra':
                cur.execute('''INSERT INTO inventario(idalmacen,idproducto,stock_actual,stock_minimo) VALUES (%s,%s,%s,0)
                               ON CONFLICT(idalmacen,idproducto) DO UPDATE SET stock_actual=inventario.stock_actual+EXCLUDED.stock_actual,fecha_actualizacion=now()''',(warehouse,product,qty))
                cur.execute('INSERT INTO detalle_compra(idcompra,idproducto,cantidad,precio_compra,subtotal) VALUES (%s,%s,%s,%s,%s)',(ident,product,qty,unit,subtotal))
            else:
                cur.execute('UPDATE inventario SET stock_actual=stock_actual-%s,fecha_actualizacion=now() WHERE idalmacen=%s AND idproducto=%s AND stock_actual>=%s RETURNING idinventario',(qty,warehouse,product,qty))
                if not cur.fetchone(): raise HTTPException(409,f"Stock insuficiente: {p['nombre_producto']}. No se registró la venta.")
                cur.execute('INSERT INTO detalle_venta(idventa,idproducto,cantidad,precio_unitario,descuento,subtotal) VALUES (%s,%s,%s,%s,%s,%s)',(ident,product,qty,unit,discount,subtotal))
        audit(cur,user['idusuario'],'REGISTRAR',name,ident,f'Total: {total}')
    return {'id':ident,'total':total}


# Anulación: conserva cabecera y detalle, revierte existencias y audita todo atómicamente.
@app.post('/api/v1/operaciones/{name}/{ident}/anular')
def cancel_tx(name: str, ident: int, data: dict, user=Depends(current_user)):
    permission, *_ = tx_config(name)
    require(user, permission)
    require(user, 'seguridad')
    reason = typed(data.get('motivo'), ('str', True, 500), 'motivo')
    pk = 'id' + name
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute(sql.SQL('SELECT estado,idalmacen FROM {} WHERE {}=%s FOR UPDATE').format(sql.Identifier(name), sql.Identifier(pk)), (ident,))
        header = cur.fetchone()
        if not header:
            raise HTTPException(404, 'Operación no encontrada.')
        if header['estado'] != 'Registrada':
            raise HTTPException(409, 'Solo se pueden anular operaciones registradas. No se realizó ningún cambio.')
        if header['idalmacen'] is None:
            raise HTTPException(409, 'La operación no tiene almacén asociado.')
        cur.execute(sql.SQL('SELECT idproducto,cantidad FROM {} WHERE {}=%s ORDER BY idproducto FOR UPDATE').format(sql.Identifier('detalle_'+name), sql.Identifier(pk)), (ident,))
        details = cur.fetchall()
        if not details:
            raise HTTPException(409, 'La operación no tiene detalles.')
        quantities = {}
        for line in details:
            product, qty = line['idproducto'], line['cantidad']
            if product is None or qty is None or qty <= 0:
                raise HTTPException(409, 'La operación contiene detalles inválidos. No se realizó ningún cambio.')
            quantities[product] = quantities.get(product, 0) + qty
        for product, qty in sorted(quantities.items()):
            # Bloquea cada fila por orden de producto, igual que el registro comercial.
            cur.execute('SELECT idinventario,stock_actual FROM inventario WHERE idalmacen=%s AND idproducto=%s FOR UPDATE', (header['idalmacen'], product))
            stock = cur.fetchone()
            if not stock or stock['stock_actual'] is None or stock['stock_actual'] < 0:
                raise HTTPException(409, f'Inventario inexistente o inválido para producto #{product}. No se anuló la operación.')
            new_stock = stock['stock_actual'] + (qty if name == 'venta' else -qty)
            if new_stock < 0:
                raise HTTPException(409, f'Stock insuficiente para revertir la compra: producto #{product}. Disponible: {stock["stock_actual"]}, requerido: {qty}. No se anuló la compra.')
            if new_stock > 2147483647:
                raise HTTPException(409, 'La reversión supera el límite de existencias.')
            cur.execute('UPDATE inventario SET stock_actual=%s,fecha_actualizacion=now() WHERE idinventario=%s', (new_stock, stock['idinventario']))
        cur.execute(sql.SQL("UPDATE {} SET estado='Anulada' WHERE {}=%s").format(sql.Identifier(name), sql.Identifier(pk)), (ident,))
        audit(cur, user['idusuario'], 'ANULAR', name, ident, reason)
    return {'ok': True, 'estado': 'Anulada'}


def cancellation_info(cur, name, ident):
    cur.execute("""SELECT descripcion AS motivo,fecha_hora FROM bitacora
                   WHERE accion='ANULAR' AND tabla_afectada=%s AND idregistro_afectado=%s
                   ORDER BY idbitacora DESC LIMIT 1""", (name, ident))
    return cur.fetchone()

# Comprobante interno: consulta de venta registrada; no altera inventario.
@app.get('/api/v1/ventas/{ident}/comprobante')
def comprobante_venta(ident: int, descargar: bool = False, user=Depends(current_user)):
    require(user, 'ventas')
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute("""SELECT v.idventa, v.fecha_venta, v.metodo_pago, v.total, v.estado,
                       concat_ws(' ', c.nombre, c.apellido) AS cliente, c.documento,
                       concat_ws(' ', u.nombre, u.apellido) AS vendedor, a.nombre_almacen
                       FROM venta v LEFT JOIN cliente c ON c.idcliente=v.idcliente
                       LEFT JOIN usuario u ON u.idusuario=v.idusuario
                       LEFT JOIN almacen a ON a.idalmacen=v.idalmacen
                       WHERE v.idventa=%s""", (ident,))
        venta = cur.fetchone()
        if not venta:
            raise HTTPException(404, 'Venta no encontrada.')
        cur.execute("""SELECT d.cantidad, d.precio_unitario, d.descuento, d.subtotal, p.nombre_producto
                       FROM detalle_venta d LEFT JOIN producto p ON p.idproducto=d.idproducto
                       WHERE d.idventa=%s ORDER BY d.iddetalle_venta""", (ident,))
        detalles = cur.fetchall()
        if venta['estado'] == 'Anulada':
            venta['anulacion'] = cancellation_info(cur, 'venta', ident)
    if not detalles:
        raise HTTPException(409, 'La venta no tiene detalles registrados.')
    contenido = generar_comprobante(venta, detalles)
    tipo = 'attachment' if descargar else 'inline'
    return Response(content=contenido, media_type='application/pdf', headers={
        'Content-Disposition': f'{tipo}; filename="CV-{ident:06d}.pdf"',
        'Cache-Control': 'no-store'
    })
