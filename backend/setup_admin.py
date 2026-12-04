"""Ejecutar localmente. No borra tablas ni registros. Crea o recupera el administrador indicado."""
from getpass import getpass
from pathlib import Path
import os
import secrets
from dotenv import set_key
from database import conectar_db
from security import hash_password
from config import PERMISSIONS, ROLE_PERMISSIONS


def main():
    env = Path(__file__).with_name('.env')
    if not env.is_file():
        raise SystemExit('No se encuentra backend/.env. Conserva el archivo que ya configuraste.')
    email = input('Correo del administrador: ').strip().lower()
    if not email or '@' not in email or len(email) > 100:
        raise SystemExit('Correo inválido.')
    password = getpass('Contraseña nueva (mínimo 10 caracteres, no se verá al escribir): ')
    if password != getpass('Repetir contraseña: '):
        raise SystemExit('Las contraseñas no coinciden.')
    hashed = hash_password(password)
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('ALTER TABLE usuario ADD COLUMN IF NOT EXISTS password_hash TEXT')
        cur.execute('CREATE UNIQUE INDEX IF NOT EXISTS usuario_correo_lower_uq ON usuario (lower(correo))')
        functions = {}
        for code, description in PERMISSIONS.items():
            cur.execute('SELECT idfuncion FROM funciones WHERE nombre_funcion=%s ORDER BY idfuncion LIMIT 1', (code,))
            row = cur.fetchone()
            if not row:
                cur.execute('INSERT INTO funciones(nombre_funcion,descripcion,estado) VALUES (%s,%s,TRUE) RETURNING idfuncion', (code,description))
                row = cur.fetchone()
            else:
                cur.execute('UPDATE funciones SET estado=TRUE WHERE idfuncion=%s', (row['idfuncion'],))
            functions[code] = row['idfuncion']
        roles = {}
        for name, permissions in ROLE_PERMISSIONS.items():
            cur.execute('SELECT idrol FROM rol WHERE lower(nombre_rol)=lower(%s) ORDER BY idrol LIMIT 1', (name,))
            row = cur.fetchone()
            if not row:
                cur.execute('INSERT INTO rol(nombre_rol,descripcion,estado) VALUES (%s,%s,TRUE) RETURNING idrol', (name, name))
                row = cur.fetchone()
            if name == 'Administrador':
                cur.execute('UPDATE rol SET estado=TRUE WHERE idrol=%s', (row['idrol'],))
            roles[name] = row['idrol']
            for code in permissions:
                cur.execute('''INSERT INTO rolfuncion(idrol,idfuncion,estado) VALUES (%s,%s,TRUE)
                               ON CONFLICT(idrol,idfuncion) DO UPDATE SET estado=TRUE''', (row['idrol'],functions[code]))
        cur.execute('SELECT idusuario FROM usuario WHERE lower(correo)=%s', (email,))
        existing = cur.fetchone()
        if existing:
            cur.execute('UPDATE usuario SET idrol=%s,password_hash=%s,estado=TRUE WHERE idusuario=%s', (roles['Administrador'],hashed,existing['idusuario']))
        else:
            cur.execute('INSERT INTO usuario(idrol,nombre,correo,password_hash,estado) VALUES (%s,%s,%s,%s,TRUE)', (roles['Administrador'],'Administrador',email,hashed))
    if len(os.getenv('JWT_SECRET','')) < 32:
        set_key(str(env), 'JWT_SECRET', secrets.token_urlsafe(48))
    print('Administrador configurado. Inicia FastAPI y accede con tu correo y contraseña.')

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('No se pudo completar la configuración:', exc)
        raise SystemExit(1)
