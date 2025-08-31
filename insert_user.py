import mysql.connector
from werkzeug.security import generate_password_hash

conn = mysql.connector.connect(
    host="localhost",
    user="projectdev3_enigma",
    password="projectdev3_enigma",  # kosongkan jika root tidak pakai password (default XAMPP)
    database="projectdev3_enigma"
)

cursor = conn.cursor()

username = "admin"
password = "Gayabebas123!"  # Ganti password yang kamu mau untuk login

hashed = generate_password_hash(password)

try:
    cursor.execute("INSERT INTO users (username, password) VALUES (%s, %s)", (username, hashed))
    conn.commit()
    print("User admin berhasil dibuat!")
except Exception as e:
    print("User sudah ada atau error:", e)

conn.close()
