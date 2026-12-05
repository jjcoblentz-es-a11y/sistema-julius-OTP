# Campo: (tipo, obligatorio, longitud máxima o None).
# Las columnas y tablas se eligen solo de esta lista, nunca de SQL recibido del cliente.
S = lambda n=100, r=False: ('str', r, n)
I = lambda r=False: ('id', r, None)
N = lambda r=False: ('int', r, None)
D = lambda r=False: ('money', r, None)
B = ('bool', False, None)

RESOURCES = {
 'usuario': ('idusuario','seguridad', {'idrol': I(True),'nombre': S(100,True),'apellido': S(100),'correo': S(100,True),'estado': B}),
 'rol': ('idrol','seguridad', {'nombre_rol': S(100,True),'descripcion': S(2000),'estado': B}),
 'funciones': ('idfuncion','seguridad', {'nombre_funcion': S(100,True),'descripcion': S(2000),'estado': B}),
 'categoria': ('idcategoria','inventario', {'nombre_categoria': S(100,True),'descripcion': S(255),'estado': B}),
 'almacen': ('idalmacen','inventario', {'nombre_almacen': S(100,True),'ubicacion': S(255),'descripcion': S(255),'estado': B}),
 'producto': ('idproducto','inventario', {'idcategoria': I(True),'codigo_producto': S(30,True),'nombre_producto': S(150,True),'descripcion': S(255),'unidad_medida': S(30,True),'precio_venta': D(True),'estado': B}),
 'inventario': ('idinventario','inventario', {'idalmacen': I(True),'idproducto': I(True),'stock_actual': N(True),'stock_minimo': N(True),'stock_maximo': N()}),
 'cliente': ('idcliente','ventas', {'nombre': S(100,True),'apellido': S(100),'documento': S(20),'telefono': S(20),'direccion': S(255),'correo': S(100),'estado': B}),
 'proveedor': ('idproveedor','compras', {'razon_social': S(150,True),'documento': S(20),'telefono': S(20),'direccion': S(255),'correo': S(100),'estado': B}),
}
PERMISSIONS = {
 'reportes': 'Generación y consulta de reportes administrativos',
 'seguridad': 'Administración de usuarios, roles, funciones y bitácora',
 'inventario': 'Administración de productos, categorías, almacenes y existencias',
 'compras': 'Administración de proveedores y compras',
 'ventas': 'Administración de clientes y ventas',
}
ROLE_PERMISSIONS = {'Administrador': list(PERMISSIONS), 'Vendedor': ['ventas'], 'Encargado de almacen': ['inventario','compras']}
