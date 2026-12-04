
from database import conectar_db

try:
    with conectar_db() as conexion:
        with conexion.cursor() as cursor:

            cursor.execute("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                AND table_type = 'BASE TABLE'
                ORDER BY table_name;
            """)

            tablas = cursor.fetchall()

            print("CONEXION EXITOSA CON SUPABASE")
            print("-----------------------------")

            for tabla in tablas:
                print(tabla["table_name"])

            print("-----------------------------")
            print("Total de tablas:", len(tablas))

except Exception as error:
    print("ERROR:", error)
