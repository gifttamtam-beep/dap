from werkzeug.security import generate_password_hash

password_baru = "Gayabebas123@"  # Ganti dengan password baru
hash_password = generate_password_hash(password_baru, method='pbkdf2:sha256')

print(hash_password)