
import os
import psycopg

from pathlib import Path
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv(
    Path(__file__).resolve().parent / ".env",
    override=True
)

def conectar_db():
    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "postgres"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        sslmode="require",
        connect_timeout=10,
        row_factory=dict_row,
        options="-c search_path=public"
    )
