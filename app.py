from flask import Flask, render_template, request, url_for, session, flash, redirect
from apscheduler.schedulers.background import BackgroundScheduler
from concurrent.futures import ThreadPoolExecutor, as_completed
from werkzeug.security import check_password_hash, generate_password_hash
from datetime import datetime, timedelta
from collections import defaultdict
from functools import wraps
import mysql.connector
import threading
import requests
import json
import time
import os

# FITUR NEW USER
def get_default_permissions():
    return [
        "dashboard",
        "list_domain",
        "setting_telegram",
        "add_domain",
        "hapus_domain",
        "cek_all_domain",
        "edit_domain"
    ]

# Fungsi cek owner
def owner_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('role') == 'owner':
            flash('Anda tidak punya akses.', 'danger')
            return redirect(url_for('dashboard_main'))
        return f(*args, **kwargs)
    return decorated_function

# --- GLOBAL UNTUK ALERT TELEGRAM ---
domain_blokir_alert_counter = defaultdict(int)  # Untuk tracking jumlah alert tiap domain
last_checked_global = None  # Untuk simpan waktu cek terakhir global

# --- KONFIGURASI FLASK ---
app = Flask(__name__)
application = app
def permission_required(permission):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if permission not in session.get('permissions', []):
                flash('Anda tidak punya akses ke fitur ini.', 'danger')
                return redirect(url_for('dashboard_main'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator
app.secret_key = 'gQf7G4s2f4gG9w9C5rU3nG8kH5zB0aV2pW2mD7rE5bU1zN6cS4sJ7kF3hG0pR8l'
app.permanent_session_lifetime = timedelta(minutes=10)

# --- FUNGSI KIRIM TELEGRAM ---
def kirim_telegram(text, user_id):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    cursor.execute("SELECT telegram_private_id, telegram_group_id FROM users WHERE id=%s", (user_id,))
    user = cursor.fetchone()
    cursor.close()
    db.close()

    chat_ids = []
    if user:
        if user.get('telegram_private_id'):
            chat_ids.append(user['telegram_private_id'])
        if user.get('telegram_group_id'):
            chat_ids.append(user['telegram_group_id'])
    else:
        chat_ids.append("7991754107")  # fallback

    TOKEN = "7947378323:AAGWFqlSiDlxcY10Ix4RyiTMAIV3-kAO-yU"  # token kamu
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    for chat_id in chat_ids:
        data = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML"
        }
        try:
            requests.post(url, data=data, timeout=10)
        except Exception as e:
            print(f"Gagal kirim telegram ke {chat_id}:", e)

def cek_status(domain, max_retries=2, timeout=10):
    API_KEY = "powerkey"
    API_URL = "https://devnusantara.my.id/asd/provider.php"

    # pastikan domain jadi list
    domains = [domain] if isinstance(domain, str) else domain
    if not domains or not isinstance(domains, list):
        return {'domain': None, 'status': 'ERROR', 'detail': {}}

    # validasi jumlah domain
    if not (1 <= len(domains) <= 5):
        return {'domain': None, 'status': 'ERROR', 'detail': {}}

    for attempt in range(max_retries):
        try:
            headers = {
                "X-API-Key": API_KEY,
                "Content-Type": "application/x-www-form-urlencoded"
            }
            data = {f"domain[{i}]": d for i, d in enumerate(domains)}

            resp = requests.post(API_URL, headers=headers, data=data, timeout=timeout)
            if resp.status_code == 200:
                result = resp.json()
                if isinstance(result, list):
                    output = []
                    for item in result:
                        detail = {
                            'kominfo': item.get('kominfo', 'UNKNOWN'),
                            'telkomsel': item.get('telkomsel', 'UNKNOWN'),
                            'indosat': item.get('indosat', 'UNKNOWN'),
                            'xl_axis': item.get('xl-axis', 'UNKNOWN'),
                            'firstmedia': item.get('firstmedia', 'UNKNOWN'),
                            'indihome': item.get('indihome', 'UNKNOWN'),
                            'biznet': item.get('biznet', 'UNKNOWN')
                        }
                        status = "AMAN" if item.get('status', '').upper() == "AMAN" else "DIBLOKIR"
                        output.append({
                            'domain': item.get('domain'),
                            'status': status,
                            'detail': detail
                        })
                    return output[0] if len(output) == 1 else output
            elif resp.status_code == 401:
                print("[ERROR] API key tidak valid")
                break
        except Exception as e:
            print(f"[ERROR] Cek domain {domains} gagal pada percobaan {attempt+1}: {e}")
            time.sleep(1)

    return {'domain': domains[0], 'status': 'ERROR', 'detail': {}}




def cek_batch_domains(domains):
    """
    Mengecek multiple domain sekaligus (maksimal 5 domain per request)
    """
    results = []
    domains = list(set(domains))  # hapus duplikat

    # proses per batch 5
    for i in range(0, len(domains), 5):
        batch = domains[i:i+5]
        try:
            res = cek_status(batch)
            if isinstance(res, list):
                results.extend(res)
            else:
                results.append(res)
        except Exception as e:
            print(f"Error processing batch {batch}: {str(e)}")
            for d in batch:
                results.append({
                    'domain': d,
                    'status': 'ERROR',
                    'detail': {}
                })
    return results


# --- FUNGSI AUTO CEK SEMUA DOMAIN ---
def auto_cek_semua_domain():
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT d.id, d.domain, d.status, d.user_id FROM domains d")
        rows = cursor.fetchall()
        prev_status_map = {row['domain']: (row['status'], row['user_id'], row['id']) for row in rows}
        
        domains = [row['domain'] for row in rows]
        results = cek_batch_domains(domains)
        
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        for r in results:
            domain = r['domain']
            if domain not in prev_status_map:
                continue
                
            prev_status, user_id, domain_id = prev_status_map[domain]
            new_status = r['status']
            detail = json.dumps(r['detail'])
            
            # Update status, detail, dan waktu cek
            cursor.execute(
                """UPDATE domains 
                SET status=%s, last_checked=%s, provider_detail=%s 
                WHERE domain=%s""",
                (new_status, now_str, detail, domain)
            )
            
            # Catat log jika status berubah
            if prev_status != new_status:
                cursor.execute(
                    """INSERT INTO domain_logs 
                    (domain_id, user_id, status_lama, status_baru, waktu, keterangan) 
                    VALUES (%s, %s, %s, %s, %s, %s)""",
                    (domain_id, user_id, prev_status, new_status, now_str, "Auto Cek")
                )
                
                # Kirim notifikasi jika sekarang diblokir
                if new_status == 'DIBLOKIR':
                    # Format detail provider untuk notifikasi
                    blocked_by = [
                        provider for provider, status 
                        in r['detail'].items() 
                        if status.upper() == 'DIBLOKIR'
                    ]
                    message = (
                        f"⚠️ Domain <b>{domain}</b> TERBLOKIR!\n"
                        f"Provider: {', '.join(blocked_by)}\n"
                        f"Status sebelumnya: {prev_status}"
                    )
                    threading.Thread(
                        target=kirim_telegram,
                        args=(message, user_id)
                    ).start()
        
        db.commit()
        
    except Exception as e:
        print(f"[ERROR] Gagal auto cek domain: {str(e)}")
        if db:
            db.rollback()
    finally:
        if cursor:
            cursor.close()
        if db:
            db.close()

# --- Koneksi Database ---
def get_db():
    return mysql.connector.connect(
        host='localhost',
        user='projectdev3_enigma',
        password='projectdev3_enigma',      # sesuaikan
        database='projectdev3_enigma'  # sesuaikan dengan DB kamu
    )

# --- LOADS ---
@app.template_filter('loads')
def json_loads_filter(s):
    import json
    return json.loads(s)

# --- SESI LOGIN ---
@app.before_request
def session_management():
    session.permanent = True

# --- LOGIN ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard_main'))

    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        ip = request.remote_addr
        db = get_db()
        cursor = db.cursor(dictionary=True)
        now = datetime.now()

        cursor.execute("SELECT * FROM login_attempts WHERE ip_address=%s", (ip,))
        attempt = cursor.fetchone()

        if attempt and attempt['locked_until'] and attempt['locked_until'] > now:
            sisa = int((attempt['locked_until'] - now).total_seconds() // 60) + 1
            flash(f'Anda dikunci karena gagal 3x. Coba lagi dalam {sisa} menit.', 'danger')
            cursor.close()
            db.close()
            return render_template('login.html')

        cursor.execute("SELECT * FROM users WHERE BINARY username=%s", (username,))
        user = cursor.fetchone()

        from werkzeug.security import check_password_hash
        if user and check_password_hash(user['password'], password):
            # CEK STATUS DI SINI!
            if user['role'] != 'owner' and user['status'] != 'approved':
                flash('Akun anda belum di-approve oleh admin/owner.', 'danger')
                cursor.close()
                db.close()
                return render_template('login.html')

            # Lanjut login
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user.get('role', 'user')

            # Atur permissions untuk owner dan user biasa
            if user.get('role') == 'owner':
                session['permissions'] = [
                    "dashboard",
                    "list_domain",
                    "add_domain",
                    "edit_domain",
                    "hapus_domain",
                    "setting_telegram",
                    "users",
                    "cek_all_domain"  # jangan lupa ini ditambahkan
                ]
            else:
                session['permissions'] = json.loads(user['permissions']) if user.get('permissions') else []

            print('Session Permissions:', session['permissions'])  # debug sementara
            cursor.execute("DELETE FROM login_attempts WHERE ip_address=%s", (ip,))
            db.commit()
            cursor.close()
            db.close()
            return redirect(url_for('dashboard_main'))
        else:
            if not attempt:
                cursor.execute(
                    "INSERT INTO login_attempts (username, ip_address, attempts, last_attempt) VALUES (%s, %s, %s, %s)",
                    (username, ip, 1, now)
                )
                db.commit()
                percobaan = 1
            else:
                percobaan = attempt['attempts'] + 1
                if percobaan >= 3:
                    locked_until = now + timedelta(hours=1)
                    cursor.execute(
                        "UPDATE login_attempts SET attempts=%s, last_attempt=%s, locked_until=%s, username=%s WHERE ip_address=%s",
                        (percobaan, now, locked_until, username, ip)
                    )
                    db.commit()
                    flash('Password salah 3x. Anda dikunci 1 jam.', 'danger')
                    cursor.close()
                    db.close()
                    return render_template('login.html')
                else:
                    cursor.execute(
                        "UPDATE login_attempts SET attempts=%s, last_attempt=%s, username=%s WHERE ip_address=%s",
                        (percobaan, now, username, ip)
                    )
                    db.commit()
            flash(f"Username atau password salah! (Percobaan {percobaan}/3)", "danger")
            cursor.close()
            db.close()
            return render_template('login.html')

    # GET
    return render_template('login.html')

# --- LOGOUT ---
@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# --- session.clear logout ---
@app.before_request
def check_user_still_exists():
    user_id = session.get('user_id')
    if user_id:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT id FROM users WHERE id=%s", (user_id,))
        user = cursor.fetchone()
        cursor.close()
        db.close()
        if not user:
            session.clear()
            flash("Akun Anda sudah tidak ada (mungkin dihapus admin).", "danger")
            return redirect(url_for('login'))

# --- DASHBOARD (sidebar statistik) ---
@app.route('/')
def dashboard_main():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    # Semua user (termasuk owner) hanya bisa melihat miliknya sendiri
    cursor.execute("SELECT * FROM domains WHERE user_id=%s", (session['user_id'],))
    domains = cursor.fetchall()
    total_domains = len(domains)
    total_aman = len([d for d in domains if d['status'] and d['status'].lower() == 'aman'])
    total_blokir = len([d for d in domains if d['status'] and d['status'].lower() == 'diblokir'])
    cursor.close()
    db.close()
    return render_template(
        'dashboard.html',
        total_domains=total_domains,
        total_aman=total_aman,
        total_blokir=total_blokir,
        username=session['username'],
        menu='dashboard'
    )

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']  # Tidak di-strip
        password = request.form['password']
        confirm_password = request.form['confirm_password']
        whatsapp = request.form['whatsapp'].strip()

        # Validasi field wajib
        if not username or not password or not whatsapp:
            flash("Semua field wajib diisi!", "danger")
            return render_template('register.html')

        # Tolak username yang mengandung spasi (di awal, akhir, atau tengah)
        if ' ' in username:
            flash("Username tidak boleh mengandung spasi sama sekali.", "danger")
            return render_template('register.html')

        if password != confirm_password:
            flash("Password dan konfirmasi password tidak sama!", "danger")
            return render_template('register.html')

        db = get_db()
        cursor = db.cursor(dictionary=True)
        # Cek username case-sensitive di database
        cursor.execute("SELECT id FROM users WHERE BINARY username=%s", (username,))
        if cursor.fetchone():
            flash("Username sudah dipakai.", "danger")
            cursor.close()
            db.close()
            return render_template('register.html')

        password_hash = generate_password_hash(password)
        
        # Set default permissions lengkap untuk user baru
        default_permissions = json.dumps([
            "dashboard",
            "list_domain",
            "setting_telegram",
            "add_domain",
            "hapus_domain",
            "cek_all_domain",
            "edit_domain"
        ])

        cursor.execute(
            "INSERT INTO users (username, password, whatsapp, status, permissions, role) VALUES (%s, %s, %s, 'pending', %s, 'member')",
            (username, password_hash, whatsapp, default_permissions)
        )
        db.commit()
        cursor.close()
        db.close()
        flash("Pendaftaran berhasil! Silakan tunggu konfirmasi admin.", "success")
        return redirect(url_for('login'))

    return render_template('register.html')

# --- MENU HOME (tabel domain utama) ---
@app.route('/list_domain')
def list_domain():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    page = request.args.get('page', 1, type=int)
    per_page = 10
    q = request.args.get('q', '').strip()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    user_id = session['user_id']

    # Semua user, termasuk owner, hanya melihat domain miliknya sendiri
    if q:
        search_sql = "SELECT COUNT(*) as total FROM domains WHERE user_id=%s AND domain LIKE %s"
        cursor.execute(search_sql, (user_id, f"%{q}%"))
        total_domains = cursor.fetchone()['total']
        cursor.execute(
            "SELECT * FROM domains WHERE user_id=%s AND domain LIKE %s ORDER BY id DESC LIMIT %s OFFSET %s",
            (user_id, f"%{q}%", per_page, (page - 1) * per_page)
        )
    else:
        cursor.execute("SELECT COUNT(*) as total FROM domains WHERE user_id=%s", (user_id,))
        total_domains = cursor.fetchone()['total']
        cursor.execute(
            "SELECT * FROM domains WHERE user_id=%s ORDER BY id DESC LIMIT %s OFFSET %s",
            (user_id, per_page, (page - 1) * per_page)
        )

    domains = cursor.fetchall()
    total_pages = (total_domains + per_page - 1) // per_page
    cursor.close()
    db.close()
    return render_template(
        'list_domain.html',
        domains=domains,
        page=page,
        total_pages=total_pages,
        menu='list_domain',
        q=q,
        offset=(page - 1) * per_page,
        total_domains=total_domains     
    )

# --- TAMBAH DOMAIN ---
@app.route('/add_domain', methods=['POST'])
@permission_required('add_domain')
def add_domain():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    domains_input = request.form.get('domains', '').strip()
    if not domains_input:
        flash('Domain tidak boleh kosong.', 'danger')
        return redirect(url_for('list_domain'))

    db = get_db()
    cursor = db.cursor(dictionary=True)

    # Ambil data user, termasuk role
    cursor.execute("SELECT max_domains, role FROM users WHERE id=%s", (session['user_id'],))
    user = cursor.fetchone()

    # Jika owner, abaikan batas max_domains (bisa set sisa tak terbatas)
    if user['role'] == 'owner':
        sisa = float('inf')  # tak terbatas
    else:
        max_domains = user['max_domains'] if user and user['max_domains'] else 10

        # Hitung domain aktif milik user sekarang
        cursor.execute("SELECT COUNT(*) as total FROM domains WHERE user_id=%s", (session['user_id'],))
        total_domains = cursor.fetchone()['total']

        sisa = max_domains - total_domains

    domains_to_add = [line.strip() for line in domains_input.split('\n') if line.strip()]

    if len(domains_to_add) > sisa:
        flash(f'Maksimal domain yang boleh kamu tambahkan: {sisa}. Ubah limit diatur oleh owner.', 'error_limit')
        cursor.close()
        db.close()
        return redirect(url_for('list_domain'))

    gagal = []
    sukses = 0
    for domain in domains_to_add:
        try:
            cursor.execute("INSERT INTO domains (domain, status, user_id) VALUES (%s, %s, %s)",
                           (domain, 'Unknown', session['user_id']))
            sukses += 1
        except Exception:
            gagal.append(domain)

    db.commit()
    cursor.close()
    db.close()

    if sukses:
        flash(f'{sukses} domain berhasil ditambahkan.', 'success')
    if gagal:
        flash(f'Domain berikut gagal ditambahkan karena sudah ada: {", ".join(gagal)}', 'danger')

    return redirect(url_for('list_domain'))

# --- EDIT DOMAIN ---
@app.route('/edit_domain/<int:domain_id>', methods=['POST'])
@permission_required('edit_domain')
def edit_domain(domain_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor(dictionary=True)
    role = session.get('role', '')

    if role == 'owner':
        cursor.execute("SELECT * FROM domains WHERE id=%s", (domain_id,))
    else:
        cursor.execute("SELECT * FROM domains WHERE id=%s AND user_id=%s", (domain_id, session['user_id']))
    domain = cursor.fetchone()

    if not domain:
        cursor.close()
        db.close()
        flash('Domain tidak ditemukan.', 'danger')
        return redirect(url_for('list_domain'))

    if request.method == 'POST':
        new_domain = request.form['domain'].strip()
        if not new_domain:
            flash('Domain tidak boleh kosong.', 'danger')
            return redirect(url_for('edit_domain', domain_id=domain_id))
        cursor2 = db.cursor()
        cursor2.execute("UPDATE domains SET domain=%s WHERE id=%s", (new_domain, domain_id))
        db.commit()
        cursor2.close()
        flash('Domain berhasil diupdate.', 'success')
        return redirect(url_for('list_domain'))

    cursor.close()
    db.close()

# --- CEK ALL DOMAIN (integrasi API cek all domain) ---
@app.route('/cek_all_domain')
@permission_required('cek_all_domain')
def cek_all_domain():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    try:
        cursor.execute("SELECT id, domain, user_id FROM domains WHERE user_id=%s", (session['user_id'],))
        domains = [row['domain'] for row in cursor.fetchall()]
        
        results = cek_batch_domains(domains)
        
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        for r in results:
            cursor.execute(
                """UPDATE domains 
                SET status=%s, last_checked=%s, provider_detail=%s 
                WHERE domain=%s AND user_id=%s""",
                (r['status'], now_str, json.dumps(r['detail']), r['domain'], session['user_id'])
            )
            
            # Kirim notifikasi jika diblokir
            if r['status'] == "DIBLOKIR":
                blocked_by = [
                    f"{provider}: {status}" 
                    for provider, status in r['detail'].items() 
                    if status.upper() == 'DIBLOKIR'
                ]
                message = (
                    f"🚨 Domain <b>{r['domain']}</b> TERBLOKIR!\n"
                    f"Provider: {', '.join(blocked_by)}\n"
                    f"Terakhir dicek: {now_str}"
                )
                kirim_telegram(message, session['user_id'])
        
        db.commit()
        flash(f"{len(results)} domain berhasil dicek.", "success")
        
    except Exception as e:
        print(f"Error checking domains: {str(e)}")
        flash("Gagal memeriksa domain", "danger")
        db.rollback()
    finally:
        cursor.close()
        db.close()
    
    return redirect(url_for("list_domain"))

# --- CEK STATUS DOMAIN (integrasi API cek domain) ---
@app.route('/cek_status_domain/<int:domain_id>')
def cek_status_domain(domain_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    try:
        # Dapatkan domain
        cursor.execute("SELECT * FROM domains WHERE id=%s", (domain_id,))
        domain_row = cursor.fetchone()
        
        if not domain_row:
            flash('Domain tidak ditemukan.', 'danger')
            return redirect(url_for('list_domain'))
            
        # Cek status
        result = cek_status(domain_row['domain'])
        
        # Update database
        cursor.execute(
            """UPDATE domains 
            SET status=%s, last_checked=NOW(), provider_detail=%s 
            WHERE id=%s""",
            (result['status'], json.dumps(result['detail']), domain_id)
        )
        
        # Kirim notifikasi jika diblokir
        if result['status'] == "DIBLOKIR":
            blocked_by = [
                f"{provider}: {status}" 
                for provider, status in result['detail'].items() 
                if status.upper() == 'DIBLOKIR'
            ]
            message = (
                f"⚠️ Domain <b>{domain_row['domain']}</b> TERBLOKIR!\n"
                f"Provider: {', '.join(blocked_by)}\n"
                f"Segera cek pengaturan domain anda."
            )
            kirim_telegram(message, domain_row['user_id'])
        
        # Format pesan untuk flash
        provider_details = [
            f"{provider.upper()}: {status}"
            for provider, status in result['detail'].items()
        ]
        flash_message = f"Status {domain_row['domain']}: {result['status']}\n" + "\n".join(provider_details)
        
        db.commit()
        flash(flash_message, 'info')
        
    except Exception as e:
        print(f"Error checking domain: {str(e)}")
        flash('Gagal memeriksa domain', 'danger')
        db.rollback()
    finally:
        cursor.close()
        db.close()
    
    return redirect(url_for('list_domain'))

# --- HAPUS DOMAIN ---
@app.route('/hapus_domain/<int:domain_id>')
@permission_required('hapus_domain')
def hapus_domain(domain_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM domains WHERE id=%s", (domain_id,))
    db.commit()
    cursor.close()
    db.close()
    flash('Domain berhasil dihapus.', 'success')
    return redirect(url_for('list_domain'))

# --- HAPUS All DOMAIN ---
@app.route('/hapus_semua_domain', methods=['POST'])
@permission_required('hapus_domain')
def hapus_semua_domain():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    db = get_db()
    cursor = db.cursor()
    # Hapus semua domain milik user yang sedang login saja
    cursor.execute("DELETE FROM domains WHERE user_id = %s", (session['user_id'],))
    db.commit()
    cursor.close()
    db.close()
    flash('Semua domain kamu berhasil dihapus!', 'success')
    return redirect(url_for('list_domain'))

# --- SETTING TELEGRAM ---
@app.route('/setting_telegram', methods=['GET', 'POST'])
def setting_telegram():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor(dictionary=True)
    user_id = session['user_id']

    if request.method == 'POST':
        telegram_private_id = request.form['telegram_private_id'].strip()
        telegram_group_id = request.form['telegram_group_id'].strip()
        cursor.execute(
            "UPDATE users SET telegram_private_id=%s, telegram_group_id=%s WHERE id=%s",
            (telegram_private_id, telegram_group_id, user_id)
        )
        db.commit()
        flash("Setting telegram berhasil disimpan.", "success")

    cursor.execute("SELECT telegram_private_id, telegram_group_id FROM users WHERE id=%s", (user_id,))
    setting = cursor.fetchone()
    cursor.close()
    db.close()
    return render_template('setting_telegram.html', setting=setting, menu='setting_telegram')

# --- MANAGE USER ---
@app.route('/users_manage', methods=['GET', 'POST'])
@permission_required('users')
def users_manage():
    menu_options = [
        ('dashboard', 'Dashboard'),
        ('list_domain', 'List Domain'),
        ('add_domain', 'Tambah Domain'),
        ('edit_domain', 'Edit Domain'),
        ('hapus_domain', 'Hapus Domain'),
        ('setting_telegram', 'Setting Telegram'),
        ('users', 'Manajemen User'),
    ]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    # Cek jika edit user
    edit_user = None
    user_permissions = []
    edit_id = request.args.get('edit_id')
    if edit_id:
        cursor.execute("SELECT * FROM users WHERE id=%s", (edit_id,))
        edit_user = cursor.fetchone()
        if edit_user:
            user_permissions = json.loads(edit_user.get('permissions') or "[]")
    # Proses simpan (tambah/edit)
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password'].strip()
        permissions = request.form.getlist('permissions')
        permissions_str = json.dumps(permissions)
        max_domains = int(request.form.get('max_domains', 10))

        if edit_id and edit_user:
            # Edit user
            if password:
                password_hash = generate_password_hash(password)
                cursor.execute(
                    "UPDATE users SET password=%s, permissions=%s, max_domains=%s WHERE id=%s",
                    (password_hash, permissions_str, max_domains, edit_id)
                )
            else:
                cursor.execute(
                    "UPDATE users SET permissions=%s, max_domains=%s WHERE id=%s",
                    (permissions_str, max_domains, edit_id)
                )
            db.commit()
            flash('User berhasil diupdate.', 'success')
            return redirect(url_for('users_manage'))
        else:
            if not username or not password:
                flash('Username dan password tidak boleh kosong.', 'danger')
            elif ' ' in username:
                flash('Username tidak boleh mengandung spasi sama sekali.', 'danger')
            else:
                # Cek username case-sensitive di database
                cursor.execute("SELECT id FROM users WHERE BINARY username=%s", (username,))
                if cursor.fetchone():
                    flash("Username sudah dipakai.", "danger")
                else:
                    password_hash = generate_password_hash(password)
                    try:
                        cursor.execute(
                            "INSERT INTO users (username, password, permissions, max_domains) VALUES (%s, %s, %s, %s)",
                            (username, password_hash, permissions_str, max_domains)
                        )
                        db.commit()
                        flash('User baru berhasil ditambahkan!', 'success')
                        return redirect(url_for('users_manage'))
                    except Exception as e:
                        flash('Gagal tambah user. Username sudah ada?', 'danger')

    # Tampilkan daftar user
    cursor.execute("SELECT * FROM users WHERE status = 'approved' ORDER BY id ASC")
    userlist = cursor.fetchall()

    # Owner tampil di atas (ambil dari role/flag owner, bisa sesuaikan logika ini)
    owner_name = 'Owner'
    cursor.execute("SELECT username FROM users WHERE role='owner' LIMIT 1")
    owner_row = cursor.fetchone()
    if owner_row:
        owner_name = owner_row['username']

    cursor.close()
    db.close()
    return render_template(
        'users_manage.html',
        userlist=userlist,
        owner_name=owner_name,
        edit_user=edit_user,
        user_permissions=user_permissions,
        menu_options=menu_options,
        menu='users'
    )

# --- HAPUS USER ---
@app.route('/delete_user/<int:user_id>')
@permission_required('users')
def delete_user(user_id):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    cursor.execute("SELECT role FROM users WHERE id=%s", (user_id,))
    user = cursor.fetchone()
    if user and user.get('role') == 'owner':
        flash('User OWNER tidak bisa dihapus!', 'danger')
    else:
        cursor2 = db.cursor()
        # Hapus semua data telegram user
        cursor2.execute("DELETE FROM telegram_config WHERE user_id=%s", (user_id,))
        # Hapus semua domain milik user ini
        cursor2.execute("DELETE FROM domains WHERE user_id=%s", (user_id,))
        # Hapus usernya
        cursor2.execute("DELETE FROM users WHERE id=%s", (user_id,))
        db.commit()
        cursor2.close()
        flash('User & seluruh domain dan setting telegram miliknya berhasil dihapus.', 'success')
    cursor.close()
    db.close()
    return redirect(url_for('users_manage'))

@app.route('/inbox')
@owner_required
def inbox():
    db = get_db()
    cursor = db.cursor(dictionary=True)
    cursor.execute("SELECT * FROM users WHERE status = 'pending'")
    pending_users = cursor.fetchall()
    cursor.close()
    db.close()
    return render_template('inbox.html', pending_users=pending_users, menu='inbox')

# Tombol Approve/Reject
@app.route('/approve_user/<int:user_id>', methods=['POST'])
@owner_required
def approve_user(user_id):
    db = get_db()
    cursor = db.cursor()
    cursor.execute("UPDATE users SET status='approved', permissions=%s WHERE id=%s", 
               (json.dumps(get_default_permissions()), user_id))
    db.commit()
    cursor.close()
    db.close()
    flash('User sudah di-approve!', 'success')
    return redirect(url_for('inbox'))

@app.route('/reject_user/<int:user_id>', methods=['POST'])
@owner_required
def reject_user(user_id):
    db = get_db()
    cursor = db.cursor()
    cursor.execute("UPDATE users SET status='rejected' WHERE id=%s", (user_id,))
    db.commit()
    cursor.close()
    db.close()
    flash('User ditolak.', 'danger')
    return redirect(url_for('inbox'))

# --- SCHEDULER UNTUK AUTO CEK ---
scheduler = BackgroundScheduler()
scheduler.add_job(auto_cek_semua_domain, 'interval', minutes=30)
scheduler.start()

if __name__ == '__main__':
    app.run(debug=True)