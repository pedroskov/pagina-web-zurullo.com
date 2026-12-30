from flask import Flask, render_template, send_file, abort, request, jsonify, redirect, url_for, flash, Response, send_from_directory
import psutil
import os
import sympy
import cv2
import threading
import re
import calendar
from collections import defaultdict
from flask import Response
import time
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_login import current_user
from werkzeug.security import generate_password_hash, check_password_hash
from flask_socketio import SocketIO, emit
import subprocess
import tempfile
import unicodedata
import mimetypes
import secrets
import datetime
from werkzeug.utils import secure_filename


app = Flask(__name__)

socketio = SocketIO(app)


@app.template_filter('format_date')
def format_date(timestamp):
    import datetime
    return datetime.datetime.fromtimestamp(timestamp).strftime('%d/%m/%Y %H:%M')

# --- Base de datos ---
RUTA_CLAVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'secret_key.txt')
if not os.path.exists(RUTA_CLAVE):
    with open(RUTA_CLAVE, 'w') as f:
        f.write(secrets.token_hex(32))
    os.chmod(RUTA_CLAVE, 0o600)
with open(RUTA_CLAVE) as f:
    app.config['SECRET_KEY'] = f.read().strip()

app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:////home/pedro/zulo.db'# Aqui poner donde quieres que se guarden las contraseñas y usuarios
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

class Usuario(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    apellidos = db.Column(db.String(100), nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    es_admin = db.Column(db.Boolean, default=False)

class Metrica(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    timestamp = db.Column(db.Integer, nullable=False)
    temp = db.Column(db.Float)
    cpu = db.Column(db.Float)
    ram = db.Column(db.Float)

class Archivo(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(200), nullable=False)
    autor = db.Column(db.String(100), nullable=False)
    nombre_fichero = db.Column(db.String(200), nullable=False)
    tipo = db.Column(db.String(10), nullable=False)  # 'txt', 'csv', 'py'
    timestamp = db.Column(db.Integer, nullable=False)

MUSICA_PATH = '/home/pedro/Desktop/musica'

class Playlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(200), nullable=False)
    carpeta = db.Column(db.String(200), unique=True, nullable=False)

class Cancion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    playlist_id = db.Column(db.Integer, db.ForeignKey('playlist.id'),
                            nullable=False, index=True)
    titulo = db.Column(db.String(300), nullable=False)
    artista = db.Column(db.String(300))
    album = db.Column(db.String(300))
    duracion = db.Column(db.Float, default=0)
    ruta = db.Column(db.String(600), unique=True, nullable=False)  # relativa a MUSICA_PATH

def recolectar_metricas():
    with app.app_context():
        db.create_all()
    while True:
        time.sleep(60)
        try:
            with app.app_context():
                stats = get_stats()
                m = Metrica(
                    timestamp=int(time.time()),
                    temp=stats['temp'] if stats['temp'] != 'N/A' else None,
                    cpu=stats['cpu'],
                    ram=stats['ram']
                )
                db.session.add(m)
                db.session.commit()
        except Exception as e:
            print(f'Error guardando métrica: {e}')

hilo_metricas = threading.Thread(target=recolectar_metricas, daemon=True)
hilo_metricas.start()


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(Usuario, int(user_id))

def get_stats():
    """Recoge estadísticas del sistema"""
    # Temperatura CPU
    try:
        with open('/sys/class/thermal/thermal_zone0/temp') as f:
            temp = round(int(f.read()) / 1000, 1)
    except:
        temp = 'N/A'

    return {
        'temp': temp,
        'cpu': psutil.cpu_percent(interval=0.5),
        'ram': psutil.virtual_memory().percent,
        'ram_total': round(psutil.virtual_memory().total / 1024**3, 1),  # GB
        'disco': psutil.disk_usage('/').percent,
        'disco_total': round(psutil.disk_usage('/').total / 1024**3, 1)  # GB
    }

UPLOADS_PATH = '/home/pedro/Desktop/proyectos/zulo/uploads'
os.makedirs(UPLOADS_PATH, exist_ok=True)


EXT_PERMITIDAS = {'txt', 'csv', 'py', 'png', 'jpg', 'jpeg'}
EXT_IMAGEN     = {'png', 'jpg', 'jpeg'}

# Límite de subida
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB

@app.errorhandler(413)
def archivo_demasiado_grande(e):
    return jsonify({'error': 'Archivo demasiado grande (máx. 16 MB).'}), 413

# --- Rutas ---

@app.route('/robots.txt')
def robots():
    return send_from_directory(app.static_folder, 'robots.txt')

@app.route('/')
def index():
    stats = get_stats()
    return render_template('index.html', stats=stats)

@app.route('/metricas')
def metricas():
    horas = int(request.args.get('horas', 1))
    desde = int(time.time()) - horas * 3600
    datos = Metrica.query.filter(Metrica.timestamp >= desde).order_by(Metrica.timestamp).all()
    return jsonify([{
        'timestamp': m.timestamp,
        'temp': m.temp,
        'cpu': m.cpu,
        'ram': m.ram
    } for m in datos])

@app.route('/datos')
def datos():
    q     = request.args.get('q', '').strip()
    desde = request.args.get('desde', '').strip()
    hasta = request.args.get('hasta', '').strip()

    consulta = Archivo.query

    if q:
        patron = f'%{q}%'
        consulta = consulta.filter(db.or_(
            Archivo.titulo.ilike(patron),
            Archivo.autor.ilike(patron),
            Archivo.nombre_fichero.ilike(patron)
        ))

    try:
        if desde:
            ts = int(datetime.datetime.strptime(desde, '%Y-%m-%d').timestamp())
            consulta = consulta.filter(Archivo.timestamp >= ts)
        if hasta:
            # +1 día para que "hasta" incluya el día entero
            ts = int(datetime.datetime.strptime(hasta, '%Y-%m-%d').timestamp()) + 86400
            consulta = consulta.filter(Archivo.timestamp < ts)
    except ValueError:
        pass  # fecha mal formada: se ignora el filtro

    archivos = consulta.order_by(Archivo.timestamp.desc()).all()
    return render_template('datos.html', archivos=archivos,
                           q=q, desde=desde, hasta=hasta)

@app.route('/datos/subir', methods=['POST'])
def datos_subir():
    titulo  = request.form.get('titulo', '').strip()
    autor   = request.form.get('autor', '').strip()
    fichero = request.files.get('fichero')

    if not titulo or not autor or not fichero:
        return jsonify({'error': 'Faltan campos.'}), 400

    original = secure_filename(fichero.filename or '')
    ext = original.rsplit('.', 1)[-1].lower() if '.' in original else ''
    if ext not in EXT_PERMITIDAS:
        return jsonify({'error': 'Formato no permitido. Solo txt, csv, py, png y jpg/jpeg.'}), 400

    nombre_seguro = f"{int(time.time())}_{original}"
    fichero.save(os.path.join(UPLOADS_PATH, nombre_seguro))

    db.session.add(Archivo(
        titulo=titulo, autor=autor,
        nombre_fichero=nombre_seguro, tipo=ext,
        timestamp=int(time.time())
    ))
    db.session.commit()
    return jsonify({'ok': True})

@app.route('/datos/ver/<int:archivo_id>')
def datos_ver(archivo_id):
    archivo = Archivo.query.get_or_404(archivo_id)
    if archivo.tipo not in EXT_IMAGEN:
        abort(404)
    mime = 'image/png' if archivo.tipo == 'png' else 'image/jpeg'
    return send_file(os.path.join(UPLOADS_PATH, archivo.nombre_fichero), mimetype=mime)

@app.route('/datos/crear_csv', methods=['POST'])
def datos_crear_csv():
    data    = request.get_json(force=True)
    titulo  = data.get('titulo', '').strip()
    autor   = data.get('autor', '').strip()
    filas   = data.get('filas', [])

    if not titulo or not autor or not filas:
        return jsonify({'error': 'Faltan datos.'}), 400

    import csv, io
    buf = io.StringIO()
    writer = csv.writer(buf)
    for fila in filas:
        writer.writerow(fila)
    contenido = buf.getvalue()

    nombre_seguro = f"{int(time.time())}_{titulo.replace(' ', '_')}.csv"
    with open(os.path.join(UPLOADS_PATH, nombre_seguro), 'w', encoding='utf-8') as f:
        f.write(contenido)

    db.session.add(Archivo(
        titulo=titulo, autor=autor,
        nombre_fichero=nombre_seguro, tipo='csv',
        timestamp=int(time.time())
    ))
    db.session.commit()
    return jsonify({'ok': True})

@app.route('/datos/descargar/<int:archivo_id>')
def datos_descargar(archivo_id):
    archivo = Archivo.query.get_or_404(archivo_id)
    return send_file(
        os.path.join(UPLOADS_PATH, archivo.nombre_fichero),
        as_attachment=True,
        download_name=archivo.nombre_fichero.split('_', 1)[-1]
    )

@app.route('/datos/eliminar/<int:archivo_id>', methods=['POST'])
@login_required
def datos_eliminar(archivo_id):
    if not current_user.es_admin:
        abort(403)
    archivo = Archivo.query.get_or_404(archivo_id)
    ruta = os.path.join(UPLOADS_PATH, archivo.nombre_fichero)
    if os.path.exists(ruta):
        os.remove(ruta)
    db.session.delete(archivo)
    db.session.commit()
    return redirect(url_for('datos'))

SATIMG_PATH = '/home/pedro/Desktop/Sat-img'
os.makedirs(SATIMG_PATH, exist_ok=True)
EXT_IMG = ('.png', '.jpg', '.jpeg', '.gif', '.webp')

PATRON_PASADA = re.compile(r'^(Meteor-M2-\d+)_(\d{2})-(\d{2})-(\d{4})_(\d{4})UTC$')
MESES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio',
         'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']

def parsear_pasada(nombre):
    """'Meteor-M2-3_16-10-2026_2157UTC' -> ('Meteor-M2-3', 2026, 10, 16, '2157') o None"""
    m = PATRON_PASADA.match(nombre)
    if not m:
        return None
    sat, dia, mes, año, hhmm = m.groups()
    dia, mes, año = int(dia), int(mes), int(año)
    if not 1 <= mes <= 12:
        return None
    return (sat, año, mes, dia, hhmm)

def clave_orden(nombre):
    p = parsear_pasada(nombre)
    return (p[1], p[2], p[3], p[4]) if p else (0, 0, 0, '')

def construir_calendarios(carpetas):
    # sat -> (año, mes) -> día -> [carpetas]
    datos = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for c in carpetas:
        p = parsear_pasada(c)
        if p:
            sat, año, mes, dia, _ = p
            datos[sat][(año, mes)][dia].append(c)

    resultado = []
    for sat in sorted(datos):
        meses = []
        for (año, mes) in sorted(datos[sat], reverse=True):   # más reciente primero
            dias = datos[sat][(año, mes)]
            semanas = []
            for semana in calendar.monthcalendar(año, mes):   # semanas empiezan en lunes
                fila = []
                for d in semana:
                    if d == 0:
                        fila.append(None)
                        continue
                    pasadas = dias.get(d, [])
                    if not pasadas:
                        url = None
                    elif len(pasadas) == 1:
                        url = '/sat-img/' + pasadas[0]
                    else:
                        url = f'/sat-img?sat={sat}&fecha={año}-{mes:02d}-{d:02d}'
                    fila.append({'dia': d, 'url': url, 'n': len(pasadas)})
                semanas.append(fila)
            meses.append({'titulo': f'{MESES[mes-1]} {año}', 'semanas': semanas})
        resultado.append({'sat': sat, 'meses': meses})
    return resultado

@app.route('/sat-img')
@app.route('/sat-img/<path:subpath>')
def satimg(subpath=''):
    base = os.path.realpath(SATIMG_PATH)
    ruta = os.path.realpath(os.path.join(base, subpath))

    # Seguridad: no salirse de la carpeta Sat-img
    if ruta != base and not ruta.startswith(base + os.sep):
        abort(403)
    if not os.path.exists(ruta):
        abort(404)

    # Si es un archivo (imagen) -> se sirve inline, el navegador la muestra
    if os.path.isfile(ruta):
        return send_file(ruta)

    entradas = os.listdir(ruta)
    carpetas = [e for e in entradas if os.path.isdir(os.path.join(ruta, e))]
    ficheros = sorted([e for e in entradas if os.path.isfile(os.path.join(ruta, e))])
    imagenes = [f for f in ficheros if f.lower().endswith(EXT_IMG)]
    otros    = [f for f in ficheros if not f.lower().endswith(EXT_IMG)]

    calendarios = []
    filtro = None
    if not subpath:
        calendarios = construir_calendarios(carpetas)
        sat   = request.args.get('sat')
        fecha = request.args.get('fecha')
        if sat and fecha:
            filtro = (sat, fecha)
            carpetas = [c for c in carpetas
                        if (p := parsear_pasada(c))
                        and p[0] == sat
                        and f'{p[1]}-{p[2]:02d}-{p[3]:02d}' == fecha]

    # Más recientes primero (por fecha real, no alfabéticamente)
    carpetas.sort(key=clave_orden, reverse=True)

    partes = subpath.split('/') if subpath else []
    migas = [{'nombre': p, 'url': '/sat-img/' + '/'.join(partes[:i+1])}
             for i, p in enumerate(partes)]

    return render_template('satimg.html',
        carpetas=carpetas, imagenes=imagenes, otros=otros,
        subpath=subpath, migas=migas, calendarios=calendarios, filtro=filtro)


SIMULACIONES_PATH = '/home/pedro/Desktop/simulaciones_metereologicas'
os.makedirs(SIMULACIONES_PATH, exist_ok=True)

def orden_natural(nombre):
    """Para que imagen2 vaya antes que imagen10"""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', nombre)]

@app.route('/simulaciones')
@app.route('/simulaciones/<path:subpath>')
def simulaciones(subpath=''):
    base = os.path.realpath(SIMULACIONES_PATH)
    ruta = os.path.realpath(os.path.join(base, subpath))

    # Seguridad: no salirse de la carpeta
    if ruta != base and not ruta.startswith(base + os.sep):
        abort(403)
    if not os.path.exists(ruta):
        abort(404)

    # Archivo: se muestra en el navegador, sin descargarse
    if os.path.isfile(ruta):
        if not ruta.lower().endswith(EXT_IMG):
            abort(404)
        return send_file(ruta)

    entradas = os.listdir(ruta)
    carpetas = sorted([e for e in entradas if os.path.isdir(os.path.join(ruta, e))],
                      key=orden_natural)
    imagenes = sorted([e for e in entradas
                       if os.path.isfile(os.path.join(ruta, e)) and e.lower().endswith(EXT_IMG)],
                      key=orden_natural)

    partes = subpath.split('/') if subpath else []
    migas = [{'nombre': p, 'url': '/simulaciones/' + '/'.join(partes[:i+1])}
             for i, p in enumerate(partes)]

    return render_template('simulaciones.html',
        carpetas=carpetas, imagenes=imagenes, subpath=subpath, migas=migas)

@app.route('/descargador', methods=['GET', 'POST'])
def youtube():
    if request.method == 'POST':
        url = request.form.get('url', '').strip()
        formato = request.form.get('formato', 'mp3')

        if not url:
            flash('Introduce una URL válida.', 'danger')
            return redirect(url_for('youtube'))

        tmp_dir = tempfile.mkdtemp()
        output_template = os.path.join(tmp_dir, '%(title)s.%(ext)s')

        try:
            if formato == 'mp3':
                cmd = ['/home/pedro/.local/bin/yt-dlp', '-x', '--audio-format', 'mp3',
       '--audio-quality', '0', '-o', output_template, url]
                mimetype = 'audio/mpeg'
                ext = '.mp3'
            else:
                cmd = ['/home/pedro/.local/bin/yt-dlp', '-f', 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]',
       '--merge-output-format', 'mp4',
       '-o', output_template, url]
                mimetype = 'video/mp4'
                ext = '.mp4'

            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

            if result.returncode != 0:
                flash('Error al descargar. Comprueba la URL.', 'danger')
                return redirect(url_for('youtube'))

            archivos = [f for f in os.listdir(tmp_dir) if f.endswith(ext)]
            if not archivos:
                flash('No se pudo generar el archivo.', 'danger')
                return redirect(url_for('youtube'))

            ruta_archivo = os.path.join(tmp_dir, archivos[0])

            def generar():
                with open(ruta_archivo, 'rb') as f:
                    while chunk := f.read(8192):
                        yield chunk
                os.remove(ruta_archivo)
                os.rmdir(tmp_dir)

            nombre = archivos[0]
            nombre_limpio = unicodedata.normalize('NFKD', nombre)
            nombre_limpio = nombre_limpio.encode('ascii', 'ignore').decode('ascii').strip()
            nombre_limpio = nombre_limpio.replace(' ', '_')
            base = nombre_limpio[:-len(ext)] if nombre_limpio.endswith(ext) else nombre_limpio
            base = base.strip('_').strip()
            if not base:
                base = 'descarga'
            nombre_limpio = base + ext
            return app.response_class(
                generar(),
                mimetype=mimetype,
                headers={'Content-Disposition': f'attachment; filename="{nombre_limpio}"'}
            )

        except subprocess.TimeoutExpired:
            flash('La descarga tardó demasiado. Inténtalo de nuevo.', 'danger')
            return redirect(url_for('youtube'))

    return render_template('descargador.html')

@app.route('/calculadoras')
def calculadoras():
    return render_template('calculadoras.html')

@app.route('/calculadoras/propagar', methods=['POST'])
def propagar_errores():
    """
    Recibe JSON:
        {
            "funcion": "x**2 * sin(y)",
            "variables": [
                {"nombre": "x", "valor": "3.0", "incert": true},
                {"nombre": "y", "valor": null,  "incert": false}
            ]
        }

    Devuelve JSON:
        {
            "derivadas": [
                {"var": "x", "latex": "\\frac{\\partial f}{\\partial x} = ..."},
                ...
            ],
            "formula_latex": "\\sigma_f = \\sqrt{...}"
        }
    """
    import sympy as sp
    from sympy.parsing.sympy_parser import (
        parse_expr, standard_transformations, implicit_multiplication_application
    )
    from flask import request, jsonify

    data = request.get_json(force=True)
    funcion_str = data.get('funcion', '').strip()
    variables   = data.get('variables', [])

    if not funcion_str or not variables:
        return jsonify({'error': 'Faltan datos.'}), 400

    try:
        # Construir namespace de símbolos
        simbolos = {v['nombre']: sp.Symbol(v['nombre']) for v in variables}

        transformations = standard_transformations + (implicit_multiplication_application,)
        f = parse_expr(funcion_str, local_dict=simbolos, transformations=transformations)

        # Variables con incertidumbre
        vars_con_incert = [v for v in variables if v['incert']]

        if not vars_con_incert:
            return jsonify({'error': 'Ninguna variable tiene incertidumbre (σ).'}), 400

        derivadas_info = []
        terminos_cuadraticos = []

        for v in vars_con_incert:
            sym   = simbolos[v['nombre']]
            sigma = sp.Symbol(f'sigma_{v["nombre"]}')

            deriv = sp.diff(f, sym)
            deriv_simplif = sp.simplify(deriv)

            # LaTeX de la derivada
            lhs = sp.latex(sp.Symbol(f'partial_f_partial_{v["nombre"]}'))
            latex_deriv = (
                r'\frac{\partial f}{\partial ' + sp.latex(sym) + r'} = '
                + sp.latex(deriv_simplif)
            )
            derivadas_info.append({'var': v['nombre'], 'latex': latex_deriv})

            # Término para la fórmula cuadrática
            terminos_cuadraticos.append((deriv_simplif * sigma) ** 2)

        # Fórmula de propagación
        suma = sp.Add(*terminos_cuadraticos)
        formula = sp.sqrt(sp.simplify(suma))
        formula_latex = r'\sigma_f = ' + sp.latex(formula)
        
        # Evaluación numérica (si hay valores y sigmas)
        valor_numerico_latex = None
        try:
            subs = {}
            for v in variables:
                if v.get('valor'):
                    subs[simbolos[v['nombre']]] = float(v['valor'])
            
            sigmas_subs = {}
            for v in vars_con_incert:
                if v.get('sigma'):
                    sigmas_subs[sp.Symbol(f'sigma_{v["nombre"]}')] = float(v['sigma'])
            
            if subs or sigmas_subs:
                formula_num = formula.subs({**subs, **sigmas_subs})
                formula_num = sp.simplify(formula_num)
                # Si es completamente numérico, evalúa a float
                if formula_num.is_number:
                    valor_float = float(formula_num.evalf(4))
                    valor_numerico_latex = r'\sigma_f = ' + f'{valor_float:.4g}'
                else:
                    # Parcialmente sustituido, sigue siendo simbólico
                    valor_numerico_latex = r'\sigma_f = ' + sp.latex(formula_num)
        except Exception:
            pass  # Si falla la evaluación numérica, simplemente no se muestra
        
        return jsonify({
            'derivadas':            derivadas_info,
            'formula_latex':        formula_latex,
            'valor_numerico_latex': valor_numerico_latex
        })

    except Exception as e:
        return jsonify({'error': f'Error al procesar la función: {str(e)}'}), 400


FISICA_PATH = '/home/pedro/Desktop/FISICA-USC'

@app.route('/fisica')
@app.route('/fisica/<path:subpath>')
def fisica(subpath=''):
    ruta_actual = os.path.join(FISICA_PATH, subpath)

    # Seguridad: evitar que alguien navegue fuera de la carpeta
    if not os.path.abspath(ruta_actual).startswith(os.path.abspath(FISICA_PATH)):
        abort(403)

    if not os.path.exists(ruta_actual):
        abort(404)

    # Si es un directorio → mostrar su contenido
    if os.path.isdir(ruta_actual):
        entradas = os.listdir(ruta_actual)

        carpetas = sorted([e for e in entradas if os.path.isdir(os.path.join(ruta_actual, e))])
        archivos = sorted([e for e in entradas if os.path.isfile(os.path.join(ruta_actual, e))])

        # Construir "migas de pan": Inicio > 1º Curso > Mecánica
        partes = subpath.split('/') if subpath else []
        migas = []
        for i, parte in enumerate(partes):
            migas.append({
                'nombre': parte,
                'url': '/fisica/' + '/'.join(partes[:i+1])
            })

        return render_template('fisica.html',
            carpetas=carpetas,
            archivos=archivos,
            subpath=subpath,
            migas=migas
        )

    # Si es un archivo → servirlo directamente
    return send_file(ruta_actual)


# --- Cámara ---
camara_activa = True
camara_lock = threading.Lock()

def generar_frames():
    cap = cv2.VideoCapture(0)
    while True:
        with camara_lock:
            if not camara_activa:
                break
        ret, frame = cap.read()
        if not ret:
            break
        _, buffer = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
    cap.release()

@app.route('/video_feed')
def video_feed():
    if not camara_activa:
        return "Cámara desconectada", 503
    return Response(generar_frames(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/camara')
def camara():
    return render_template('camara.html', activa=camara_activa)


# --- Login / Logout ---
from flask import request, redirect, url_for

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        usuario = Usuario.query.filter_by(username=username).first()
        if usuario and check_password_hash(usuario.password, password):
            login_user(usuario)
            if current_user.es_admin:
                return redirect(url_for('admin'))
            return redirect(url_for('perfil'))
        return render_template('login.html', error='Usuario o contraseña incorrectos')
    return render_template('login.html', error=None)

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))

@app.route('/admin')
@login_required
def admin():
    if not current_user.es_admin:
        abort(403)
    return render_template('admin.html', camara_activa=camara_activa)

@app.route('/admin/toggle_camara', methods=['POST'])
@login_required
def toggle_camara():
    if not current_user.es_admin:
        abort(403)
    global camara_activa
    camara_activa = not camara_activa
    return redirect(url_for('admin'))

@app.route('/admin/logs')
@login_required
def admin_logs():
    if not current_user.es_admin:
        abort(403)
    try:
        resultado = os.popen('journalctl -u zulo -n 100 --no-pager --output=short').read()
    except Exception as e:
        resultado = f'Error al leer logs: {e}'
    return jsonify({'logs': resultado})

# --- Chat ---
usuarios_conectados = {}

@app.route('/chat')
def chat():
    return render_template('chat.html')

@socketio.on('entrar')
def handle_entrar(data):
    usuarios_conectados[request.sid] = {'nombre': data['nombre'], 'color': data['color']}
    emit('mensaje', {'nombre': 'Sistema', 'texto': data['nombre'] + ' ha entrado al chat', 'color': '#8b949e'}, broadcast=True)
    emit('usuarios', list(usuarios_conectados.values()), broadcast=True)

@socketio.on('mensaje')
def handle_mensaje(data):
    emit('mensaje', data, broadcast=True)

@socketio.on('disconnect')
def handle_disconnect():
    usuario = usuarios_conectados.pop(request.sid, None)
    if usuario:
        emit('mensaje', {'nombre': 'Sistema', 'texto': usuario['nombre'] + ' se ha desconectado', 'color': '#8b949e'}, broadcast=True)
        emit('usuarios', list(usuarios_conectados.values()), broadcast=True)


# --- Registro ---
@app.route('/registro', methods=['GET', 'POST'])
def registro():
    if request.method == 'POST':
        nombre    = request.form.get('nombre', '').strip()
        apellidos = request.form.get('apellidos', '').strip()
        username  = request.form.get('username', '').strip()
        password  = request.form.get('password', '').strip()

        if not nombre or not apellidos or not username or not password:
            return render_template('registro.html', error='Rellena todos los campos.')

        if Usuario.query.filter_by(username=username).first():
            return render_template('registro.html', error='Ese nombre de usuario ya existe.')

        nuevo = Usuario(
            nombre=nombre,
            apellidos=apellidos,
            username=username,
            password=generate_password_hash(password),
            es_admin=False
        )
        db.session.add(nuevo)
        db.session.commit()
        login_user(nuevo)
        return redirect(url_for('perfil'))

    return render_template('registro.html', error=None)


# --- Perfil ---
@app.route('/perfil')
@login_required
def perfil():
    return render_template('perfil.html')

@app.route('/perfil/editar', methods=['POST'])
@login_required
def perfil_editar():
    nombre    = request.form.get('nombre', '').strip()
    apellidos = request.form.get('apellidos', '').strip()
    username  = request.form.get('username', '').strip()

    if not nombre or not apellidos or not username:
        return render_template('perfil.html', error_editar='Rellena todos los campos.')

    # Comprobar que el username no lo use otro
    existente = Usuario.query.filter_by(username=username).first()
    if existente and existente.id != current_user.id:
        return render_template('perfil.html', error_editar='Ese nombre de usuario ya está en uso.')

    current_user.nombre    = nombre
    current_user.apellidos = apellidos
    current_user.username  = username
    db.session.commit()
    return render_template('perfil.html', ok_editar='Datos actualizados correctamente.')

@app.route('/perfil/cambiar_password', methods=['POST'])
@login_required
def perfil_cambiar_password():
    actual   = request.form.get('actual', '')
    nueva    = request.form.get('nueva', '').strip()
    repetir  = request.form.get('repetir', '').strip()

    if not check_password_hash(current_user.password, actual):
        return render_template('perfil.html', error_pass='Contraseña actual incorrecta.')
    if len(nueva) < 6:
        return render_template('perfil.html', error_pass='La nueva contraseña debe tener al menos 6 caracteres.')
    if nueva != repetir:
        return render_template('perfil.html', error_pass='Las contraseñas no coinciden.')

    current_user.password = generate_password_hash(nueva)
    db.session.commit()
    return render_template('perfil.html', ok_pass='Contraseña cambiada correctamente.')


@app.route('/admin/usuarios')
@login_required
def admin_usuarios():
    if not current_user.es_admin:
        abort(403)
    usuarios = Usuario.query.filter_by(es_admin=False).order_by(Usuario.id).all()
    return jsonify([{
        'id': u.id,
        'nombre': u.nombre,
        'apellidos': u.apellidos,
        'username': u.username
    } for u in usuarios])

@app.route('/admin/reset_password/<int:user_id>', methods=['POST'])
@login_required
def admin_reset_password(user_id):
    if not current_user.es_admin:
        abort(403)
    usuario = Usuario.query.get_or_404(user_id)
    usuario.password = generate_password_hash('reset1234')
    db.session.commit()
    return jsonify({'ok': True, 'username': usuario.username})

@app.route('/admin/eliminar_usuario/<int:user_id>', methods=['POST'])
@login_required
def admin_eliminar_usuario(user_id):
    if not current_user.es_admin:
        abort(403)
    usuario = Usuario.query.get_or_404(user_id)
    db.session.delete(usuario)
    db.session.commit()
    return jsonify({'ok': True})

@app.route('/musica')
@login_required
def musica():
    playlists = Playlist.query.order_by(Playlist.nombre).all()
    datos = [{
        'id': p.id,
        'nombre': p.nombre,
        'total': Cancion.query.filter_by(playlist_id=p.id).count()
    } for p in playlists]
    return render_template('musica.html', playlists=datos)

@app.route('/musica/api/playlist/<int:playlist_id>')
@login_required
def musica_api_playlist(playlist_id):
    Playlist.query.get_or_404(playlist_id)
    canciones = (Cancion.query.filter_by(playlist_id=playlist_id)
                 .order_by(Cancion.artista, Cancion.titulo).all())
    return jsonify([{
        'id': c.id,
        'titulo': c.titulo,
        'artista': c.artista,
        'album': c.album,
        'duracion': c.duracion
    } for c in canciones])

@app.route('/musica/audio/<int:cancion_id>')
@login_required
def musica_audio(cancion_id):
    c = Cancion.query.get_or_404(cancion_id)

    base = os.path.realpath(MUSICA_PATH)
    ruta = os.path.realpath(os.path.join(base, c.ruta))
    if os.path.commonpath([base, ruta]) != base or not os.path.isfile(ruta):
        abort(404)

    mime = mimetypes.guess_type(ruta)[0] or 'audio/mpeg'

    return send_file(ruta, mimetype=mime, conditional=True)


if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=8080, debug=False, log_output=True)