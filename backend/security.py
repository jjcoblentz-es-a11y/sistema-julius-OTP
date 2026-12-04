import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
import jwt
from fastapi import HTTPException, Request
from database import conectar_db

COOKIE = 'julius_session'


def hash_password(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 256:
        raise ValueError('La contraseña debe tener entre 10 y 256 caracteres.')
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
    return f'pbkdf2_sha256$600000${salt}${digest}'


def verify_password(password, stored):
    if not stored or not isinstance(password, str) or len(password) > 256:
        return False
    try:
        algo, rounds, salt, digest = stored.split('$')
        if algo != 'pbkdf2_sha256' or int(rounds) != 600000:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(actual, digest)
    except (ValueError, TypeError):
        return False


def secret():
    value = os.getenv('JWT_SECRET', '')
    if len(value) < 32:
        raise HTTPException(503, 'Ejecuta python setup_admin.py antes de iniciar sesión.')
    return value


def issue_token(uid):
    now = datetime.now(timezone.utc)
    return jwt.encode({'sub': str(uid), 'iat': now, 'exp': now + timedelta(hours=8), 'aud': 'julius-local'}, secret(), algorithm='HS256')


def current_user(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, 'Inicia sesión.')
    try:
        claims = jwt.decode(token, secret(), algorithms=['HS256'], audience='julius-local', options={'require': ['sub', 'exp', 'iat']})
        uid = int(claims['sub'])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise HTTPException(401, 'Sesión vencida o inválida.')
    with conectar_db() as conn, conn.cursor() as cur:
        cur.execute('''SELECT u.idusuario,u.nombre,u.apellido,u.correo,u.idrol,r.nombre_rol
                       FROM usuario u JOIN rol r ON r.idrol=u.idrol
                       WHERE u.idusuario=%s AND u.estado IS TRUE AND r.estado IS TRUE''', (uid,))
        user = cur.fetchone()
        if not user:
            raise HTTPException(401, 'Usuario o rol inactivo.')
        cur.execute('''SELECT f.nombre_funcion FROM rolfuncion rf JOIN funciones f USING(idfuncion)
                       WHERE rf.idrol=%s AND rf.estado IS TRUE AND f.estado IS TRUE''', (user['idrol'],))
        user['permisos'] = [r['nombre_funcion'] for r in cur.fetchall()]
    return user


def require(user, permission):
    if permission not in user['permisos']:
        raise HTTPException(403, 'No tienes permiso para esta operación.')


def audit(cur, uid, action, table, ident=None, description=None):
    cur.execute('''INSERT INTO bitacora(idusuario,accion,tabla_afectada,idregistro_afectado,descripcion)
                   VALUES (%s,%s,%s,%s,%s)''', (uid, action, table, ident, description))
