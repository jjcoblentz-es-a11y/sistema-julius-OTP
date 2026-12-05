"""Ejecutar una vez desde la raíz del proyecto. No accede a la base de datos."""
from pathlib import Path
import sys
import re

ROOT=Path(__file__).resolve().parent

def replace_once(text, old, new, name):
    if new in text: return text
    if text.count(old)!=1: raise ValueError(f'{name}: no coincide con la versión de anulaciones; no se modificó ningún archivo.')
    return text.replace(old,new,1)

def main():
    files={p:(ROOT/p).read_text(encoding='utf-8-sig') for p in ('backend/main.py','backend/config.py','frontend/app.js','frontend/index.html')}
    for p in ('backend/reportes.py','frontend/reportes.js'):
        if not (ROOT/p).is_file(): raise ValueError('Falta '+p)
    m=files['backend/main.py']; c=files['backend/config.py']; j=files['frontend/app.js']; h=files['frontend/index.html']
    m=replace_once(m,'from comprobante import generar_comprobante','from comprobante import generar_comprobante\nfrom reportes import router as reportes_router','main.py')
    m=replace_once(m,"app.mount('/static', StaticFiles(directory=FRONTEND), name='static')","app.mount('/static', StaticFiles(directory=FRONTEND), name='static')\napp.include_router(reportes_router)",'main.py')
    c=replace_once(c,"\nPERMISSIONS = {","\nPERMISSIONS = {\n 'reportes': 'Generación y consulta de reportes administrativos',",'config.py')
    j=replace_once(j,'const groups=[',"for(const [tipo,info] of Object.entries(reportInfo))defs['report_'+tipo]={...info,report:true};\nconst groups=[",'app.js grupos')
    j=replace_once(j,"['COMPRAS Y VENTAS',['cliente','proveedor','compra','venta']]];","['COMPRAS Y VENTAS',['cliente','proveedor','compra','venta']],['REPORTES',['report_venta','report_compra','report_proveedor','report_inventario']]];",'app.js orden')
    j=replace_once(j,"function can(k){return user?.permisos.includes(defs[k]?.perm)}","function can(k){return !!user?.permisos.includes(defs[k]?.perm)&&(!defs[k]?.report||user.permisos.includes('reportes'))}",'app.js permisos')
    j=replace_once(j,"if(k==='inicio')await dashboard(version);else await list(k,version);","if(k==='inicio')await dashboard(version);else if(defs[k]?.report)await reportPage(k,version);else await list(k,version);",'app.js navegación')
    j=replace_once(j,"['seguridad','inventario','compras','ventas'].includes(r.nombre_funcion)","['seguridad','inventario','compras','ventas','reportes'].includes(r.nombre_funcion)",'app.js protección')
    j=j.replace('seguridad, inventario, compras y ventas controlan','seguridad, inventario, compras, ventas y reportes controlan')
    j=replace_once(j,"['Compras y ventas','cart','Control de entradas y salidas. ',can('venta')?'venta':'compra']].filter(m=>can(m[3]));","['Compras y ventas','cart','Control de entradas y salidas. ',can('venta')?'venta':'compra'],['Reportes','log','Consulta y exporta reportes administrativos.', ['report_venta','report_compra','report_proveedor','report_inventario'].find(can)]].filter(m=>can(m[3]));",'app.js dashboard')
    h=replace_once(h,'<script defer src="/static/app.js"></script>','<script defer src="/static/reportes.js"></script><script defer src="/static/app.js"></script>','index.html')
    # Comprobar sintaxis Python antes de escribir y no modificar los secretos.
    compile(m,'main.py','exec');compile(c,'config.py','exec')
    for p,content in zip(files,(m,c,j,h)):
        (ROOT/p).write_text(content,encoding='utf-8')
    print('Reportes integrados. Ejecuta crear_reportes.sql en Supabase antes de iniciar el sistema.')

if __name__=='__main__':
    try: main()
    except (OSError,ValueError,SyntaxError) as e:
        print('ERROR:',e);sys.exit(1)
