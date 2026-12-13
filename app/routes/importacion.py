# app/routes/importacion.py
from flask import (
    Blueprint, render_template, request, redirect, url_for, flash,
    session, send_file,
)
from app import db
from app.models import Socio, TipoSocio, CategoriaSocio, Rol, Usuario
from app.forms import ImportacionForm
from app.services.socio_service import SocioService
from app.utils import current_empresa
import pandas as pd
import re
from datetime import datetime
import io
from openpyxl import Workbook
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from io import BytesIO
from app.decorators import requiere_ver, requiere_editar
from app.auditoria import auditar

def _normalizar_int(valor):
    if valor is None or pd.isna(valor):
        return ''
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()

importacion_bp = Blueprint('importacion', __name__, url_prefix='/importacion')

CAMPOS_ESPERADOS = [
    'numero_socio', 'apellido', 'nombre', 'tipo_documento', 'nro_documento',
    'fecha_nacimiento', 'email', 'telefono', 'calle', 'altura', 'ciudad', 
    'tipo_socio', 'categoria_socio', 'id_familia', 'fecha_alta', 'fecha_baja', 'cobrador', 'observaciones'
]

TIPOS_DOCUMENTO_VALIDOS = ['DNI', 'CI', 'Pasaporte', 'Otro']


@importacion_bp.route('/descargar-plantilla')
@requiere_ver('importacion')
def descargar_plantilla():
    """Genera y descarga una plantilla Excel con validaciones de datos."""
    empresa = current_empresa()
    if not empresa:
        flash('Primero debes crear un club.', 'warning')
        return redirect(url_for('main.index'))

    tipos_socio = [t.nombre for t in TipoSocio.query.filter_by(
        activo=True, id_empresa=empresa.id
    ).all()]
    categorias = [c.nombre for c in CategoriaSocio.query.filter_by(
        activo=True, id_empresa=empresa.id
    ).all()]
    
    # Buscar cobradores activos
    rol_cobrador = Rol.query.filter_by(nombre='Cobrador', id_empresa=empresa.id).first()
    cobradores = []
    if rol_cobrador:
        cobradores = [c.nombre for c in Usuario.query.filter_by(
            id_rol=rol_cobrador.id, id_empresa=empresa.id, activo=True
        ).all()]

    wb = Workbook()
    ws = wb.active
    ws.title = "Datos"

    headers = [
        'numero_socio', 'apellido', 'nombre', 'tipo_documento', 'nro_documento',
        'fecha_nacimiento', 'email', 'telefono', 'calle', 'altura', 'ciudad', 
        'tipo_socio', 'categoria_socio', 'id_familia', 'fecha_alta', 'fecha_baja', 'cobrador', 'observaciones'
    ]

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="2F75B5", end_color="2F75B5", fill_type="solid")
    header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin_border = Border(
        left=Side(style='thin'), right=Side(style='thin'),
        top=Side(style='thin'), bottom=Side(style='thin')
    )

    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border

    # Validaciones (Corregidas las letras de las columnas según el orden del array headers)
    dv_documento = DataValidation(
        type="list", formula1='"DNI,CI,Pasaporte,Otro"', allow_blank=False,
        showErrorMessage=True, errorTitle="Tipo de documento inválido",
        error="Selecciona un tipo de documento válido: DNI, CI, Pasaporte u Otro."
    )
    ws.add_data_validation(dv_documento)
    dv_documento.add('D2:D1048576')

    if tipos_socio:
        formula_tipos = '"' + ','.join(tipos_socio) + '"'
        dv_tipo = DataValidation(
            type="list", formula1=formula_tipos, allow_blank=False,
            showErrorMessage=True, errorTitle="Tipo de socio inválido",
            error=f"Selecciona un tipo de socio válido: {', '.join(tipos_socio)}"
        )
        ws.add_data_validation(dv_tipo)
        dv_tipo.add('L2:L1048576')

    if categorias:
        formula_categorias = '"' + ','.join(categorias) + '"'
        dv_categoria = DataValidation(
            type="list", formula1=formula_categorias, allow_blank=False,
            showErrorMessage=True, errorTitle="Categoría inválida",
            error=f"Selecciona una categoría válida: {', '.join(categorias)}"
        )
        ws.add_data_validation(dv_categoria)
        dv_categoria.add('M2:M1048576')

    dv_fecha_nac = DataValidation(
        type="date", operator="greaterThanOrEqual", formula1="1900-01-01", allow_blank=True,
        showErrorMessage=True, errorTitle="Formato inválido",
        error="Usa formato YYYY-MM-DD (ej. 1990-07-10)"
    )
    ws.add_data_validation(dv_fecha_nac)
    dv_fecha_nac.add('F2:F1048576')

    dv_fecha_alta = DataValidation(
        type="date", operator="greaterThanOrEqual", formula1="1900-01-01", allow_blank=True,
        showErrorMessage=True, errorTitle="Formato inválido",
        error="Usa formato YYYY-MM-DD (ej. 2026-07-10)"
    )
    ws.add_data_validation(dv_fecha_alta)
    dv_fecha_alta.add('O2:O1048576')

    dv_fecha_baja = DataValidation(
        type="date", operator="greaterThanOrEqual", formula1="1900-01-01", allow_blank=True,
        showErrorMessage=True, errorTitle="Formato inválido",
        error="Usa formato YYYY-MM-DD (ej. 2026-07-10)"
    )
    ws.add_data_validation(dv_fecha_baja)
    dv_fecha_baja.add('P2:P1048576')

    # Validación para Cobrador (Permite vacío)
    if cobradores:
        formula_cobradores = '"' + ','.join(cobradores) + ',"'
        dv_cobrador = DataValidation(
            type="list", formula1=formula_cobradores, allow_blank=True,
            showErrorMessage=True, errorTitle="Cobrador inválido",
            error="Selecciona un cobrador válido de la lista o deja vacío."
        )
        ws.add_data_validation(dv_cobrador)
        dv_cobrador.add('Q2:Q1048576')

    # Anchos de columnas
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[chr(64 + col)].width = 18
    ws.column_dimensions['A'].width = 15
    ws.column_dimensions['B'].width = 25
    ws.column_dimensions['C'].width = 25
    ws.column_dimensions['I'].width = 25
    ws.column_dimensions['J'].width = 10
    ws.column_dimensions['K'].width = 20
    ws.column_dimensions['Q'].width = 25
    ws.column_dimensions['R'].width = 40 

    ws2 = wb.create_sheet("Instrucciones")
    ws2.column_dimensions['A'].width = 30
    ws2.column_dimensions['B'].width = 60

    instrucciones = [
        ("INSTRUCCIONES PARA LA CARGA DE SOCIOS", ""),
        ("", ""),
        ("Campos obligatorios (*)", ""),
        ("apellido", "Apellido del socio (requerido)"),
        ("nombre", "Nombre del socio (requerido)"),
        ("tipo_documento", "DNI, CI, Pasaporte u Otro (requerido)"),
        ("nro_documento", "Número de documento (requerido, solo números)"),
        ("tipo_socio", f"Debe coincidir con: {', '.join(tipos_socio) if tipos_socio else 'Ninguno creado'}"),
        ("categoria_socio", f"Debe coincidir con: {', '.join(categorias) if categorias else 'Ninguna creada'}"),
        ("", ""),
        ("Campos opcionales", ""),
        ("numero_socio", "Si se deja vacío, se asigna automáticamente (ej. 1 → 0001)."),
        ("fecha_nacimiento", "Formato YYYY-MM-DD (ej. 1985-04-12)."),
        ("email", "Correo electrónico del socio."),
        ("telefono", "Teléfono de contacto."),
        ("calle / altura / ciudad", "Datos del domicilio."),
        ("id_familia", "Número de socio principal (solo para familiares)."),
        ("fecha_alta", "Formato YYYY-MM-DD. Si está vacío, se usa la fecha actual."),
        ("fecha_baja", "Formato YYYY-MM-DD. Solo para socios inactivos."),
        ("cobrador", "Nombre del cobrador asignado (debe estar en la lista)."),
    ]

    for row, (col_a, col_b) in enumerate(instrucciones, 1):
        if "INSTRUCCIONES" in col_a:
            ws2.cell(row=row, column=1, value=col_a).font = Font(bold=True, size=12)
        else:
            ws2.cell(row=row, column=1, value=col_a)
            ws2.cell(row=row, column=2, value=col_b)

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return send_file(
        output,
        download_name='plantilla_importacion_socios.xlsx',
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


@importacion_bp.route('/', methods=['GET', 'POST'])
@requiere_editar('importacion')
def index():
    empresa = current_empresa()
    if not empresa:
        flash('Primero debes crear un club (empresa).', 'warning')
        return redirect(url_for('main.index'))

    form = ImportacionForm()
    if form.validate_on_submit():
        file = form.archivo.data
        if not file:
            flash('No se seleccionó ningún archivo.', 'danger')
            return redirect(url_for('importacion.index'))

        try:
            if file.filename.endswith('.csv'):
                df = pd.read_csv(file)
            else:
                df = pd.read_excel(file, engine='openpyxl')
        except Exception as e:
            flash(f'Error al leer el archivo: {str(e)}', 'danger')
            return redirect(url_for('importacion.index'))

        columnas_faltantes = [col for col in CAMPOS_ESPERADOS if col not in df.columns]
        if columnas_faltantes:
            flash(f'Columnas faltantes: {", ".join(columnas_faltantes)}', 'danger')
            return redirect(url_for('importacion.index'))

        registros_validos = []
        registros_invalidos = []

        # Mapeos normalizados
        tipos_socio_map = {
            t.nombre.strip().lower(): {'id': t.id, 'nombre': t.nombre}
            for t in TipoSocio.query.filter_by(id_empresa=empresa.id).all()
        }
        categorias_map = {
            c.nombre.strip().lower(): {'id': c.id, 'nombre': c.nombre}
            for c in CategoriaSocio.query.filter_by(id_empresa=empresa.id).all()
        }
        
        # Mapa de cobradores
        rol_cobrador = Rol.query.filter_by(nombre='Cobrador', id_empresa=empresa.id).first()
        cobradores_map = {}
        if rol_cobrador:
            cobradores_map = {
                c.nombre.strip().lower(): c.id
                for c in Usuario.query.filter_by(id_rol=rol_cobrador.id, id_empresa=empresa.id, activo=True).all()
            }

        socios_existentes_nums = {
            s.numero_socio: s.id
            for s in Socio.query.filter_by(id_empresa=empresa.id).all()
        }
        socios_existentes_docs = {
            s.nro_documento: s.id
            for s in Socio.query.filter_by(id_empresa=empresa.id).all()
        }

        for idx, row in df.iterrows():
            errores = []
            datos_fila = {}

            # Validaciones básicas
            for campo in ['apellido', 'nombre', 'tipo_documento', 'nro_documento']:
                valor = row.get(campo)
                if pd.isna(valor) or str(valor).strip() == '':
                    errores.append(f'{campo} es obligatorio')
                else:
                    datos_fila[campo] = str(valor).strip()

            tipo_doc = str(row.get('tipo_documento', '')).strip().title()
            tipo_doc_upper = tipo_doc.upper()
            if tipo_doc_upper in ['DNI', 'CI']:
                tipo_doc = tipo_doc_upper
                
            if tipo_doc and tipo_doc not in TIPOS_DOCUMENTO_VALIDOS:
                errores.append(f'tipo_documento inválido: {tipo_doc}')
            else:
                datos_fila['tipo_documento'] = tipo_doc

            nro_doc = _normalizar_int(row.get('nro_documento'))
            if nro_doc:
                if not re.match(r'^\d+$', nro_doc):
                    errores.append('nro_documento debe contener solo números')
                elif nro_doc in socios_existentes_docs:
                    errores.append('nro_documento ya existe en la base de datos')
                else:
                    datos_fila['nro_documento'] = nro_doc
            else:
                datos_fila['nro_documento'] = ''

            # Fechas
            fecha_nac = row.get('fecha_nacimiento')
            if not pd.isna(fecha_nac) and fecha_nac is not None:
                if hasattr(fecha_nac, 'strftime'):
                    datos_fila['fecha_nacimiento'] = fecha_nac.strftime('%Y-%m-%d')
                else:
                    datos_fila['fecha_nacimiento'] = str(fecha_nac)
            else:
                datos_fila['fecha_nacimiento'] = None

            fecha_alta = row.get('fecha_alta')
            if not pd.isna(fecha_alta) and fecha_alta is not None:
                if hasattr(fecha_alta, 'strftime'):
                    datos_fila['fecha_alta'] = fecha_alta.strftime('%Y-%m-%d %H:%M:%S')
                else:
                    datos_fila['fecha_alta'] = str(fecha_alta)
            else:
                datos_fila['fecha_alta'] = None

            fecha_baja = row.get('fecha_baja')
            if not pd.isna(fecha_baja) and fecha_baja is not None:
                if hasattr(fecha_baja, 'strftime'):
                    datos_fila['fecha_baja'] = fecha_baja.strftime('%Y-%m-%d %H:%M:%S')
                else:
                    datos_fila['fecha_baja'] = str(fecha_baja)
            else:
                datos_fila['fecha_baja'] = None

            # Tipo y Categoría
            tipo_socio_input = str(row.get('tipo_socio', '')).strip().lower()
            if tipo_socio_input:
                if tipo_socio_input in tipos_socio_map:
                    datos_fila['id_tipo_socio'] = tipos_socio_map[tipo_socio_input]['id']
                    datos_fila['tipo_socio'] = tipos_socio_map[tipo_socio_input]['nombre']
                else:
                    errores.append(f'tipo_socio "{row.get("tipo_socio")}" no existe')
            else:
                errores.append('tipo_socio es obligatorio')
                datos_fila['tipo_socio'] = ''
                datos_fila['id_tipo_socio'] = None

            categoria_input = str(row.get('categoria_socio', '')).strip().lower()
            if categoria_input:
                if categoria_input in categorias_map:
                    datos_fila['id_categoria_socio'] = categorias_map[categoria_input]['id']
                    datos_fila['categoria_socio'] = categorias_map[categoria_input]['nombre']
                else:
                    errores.append(f'categoria_socio "{row.get("categoria_socio")}" no existe')
            else:
                errores.append('categoria_socio es obligatorio')
                datos_fila['categoria_socio'] = ''
                datos_fila['id_categoria_socio'] = None

            # Cobrador
            cobrador_input = str(row.get('cobrador', '')).strip().lower()
            if cobrador_input:
                if cobrador_input in cobradores_map:
                    datos_fila['id_cobrador'] = cobradores_map[cobrador_input]
                else:
                    errores.append(f'cobrador "{row.get("cobrador")}" no existe o no está activo')
            else:
                datos_fila['id_cobrador'] = None

            obs = row.get('observaciones')
            if not pd.isna(obs) and obs is not None:
                datos_fila['observaciones'] = str(obs).strip()[:2000] # Truncamos por si acaso
            else:
                datos_fila['observaciones'] = None

            # Datos de contacto y dirección
            email = str(row.get('email', '')).strip() if not pd.isna(row.get('email')) else ''
            if email and not re.match(r'^[^@]+@[^@]+\.[^@]+$', email):
                errores.append('email inválido')
            datos_fila['email'] = email if email else None

            datos_fila['telefono'] = str(row.get('telefono', '')).strip() if not pd.isna(row.get('telefono')) else None
            
            datos_fila['calle'] = str(row.get('calle', '')).strip() if not pd.isna(row.get('calle')) else None
            datos_fila['altura'] = str(row.get('altura', '')).strip() if not pd.isna(row.get('altura')) else None
            datos_fila['ciudad'] = str(row.get('ciudad', '')).strip() if not pd.isna(row.get('ciudad')) else None

            # Número de socio y familia
            numero_socio_raw = _normalizar_int(row.get('numero_socio'))
            if numero_socio_raw:
                try:
                    num = int(numero_socio_raw)
                    if num <= 0:
                        errores.append('número de socio debe ser mayor a 0')
                    else:
                        numero_socio = f"{num:04d}"
                        if numero_socio in socios_existentes_nums:
                            errores.append(f'número de socio "{numero_socio}" ya existe')
                        else:
                            datos_fila['numero_socio'] = numero_socio
                except ValueError:
                    errores.append('número de socio debe contener solo dígitos')
                    datos_fila['numero_socio'] = None
            else:
                datos_fila['numero_socio'] = None

            id_familia_raw = _normalizar_int(row.get('id_familia'))
            if id_familia_raw:
                try:
                    num_fam = int(id_familia_raw)
                    if num_fam <= 0:
                        errores.append('id_familia debe ser mayor a 0')
                    else:
                        id_familia_norm = f"{num_fam:04d}"
                        socio_familia = Socio.query.filter_by(
                            numero_socio=id_familia_norm, id_empresa=empresa.id
                        ).first()
                        if not socio_familia:
                            errores.append(f'id_familia "{id_familia_norm}" no corresponde a un socio existente')
                        else:
                            datos_fila['id_familia'] = socio_familia.id
                except ValueError:
                    errores.append('id_familia debe contener solo dígitos')
                    datos_fila['id_familia'] = None
            else:
                datos_fila['id_familia'] = None

            if errores:
                registros_invalidos.append({
                    'fila': idx + 2,
                    'errores': errores,
                    'datos': datos_fila
                })
            else:
                registro = {
                    'apellido': datos_fila['apellido'],
                    'nombre': datos_fila['nombre'],
                    'tipo_documento': datos_fila['tipo_documento'],
                    'nro_documento': datos_fila['nro_documento'],
                    'fecha_nacimiento': datos_fila['fecha_nacimiento'],
                    'email': datos_fila['email'],
                    'telefono': datos_fila['telefono'],
                    'calle': datos_fila['calle'],
                    'altura': datos_fila['altura'],
                    'ciudad': datos_fila['ciudad'],
                    'id_tipo_socio': datos_fila['id_tipo_socio'],
                    'id_categoria_socio': datos_fila['id_categoria_socio'],
                    'id_cobrador': datos_fila['id_cobrador'],
                    'observaciones': datos_fila['observaciones'],
                    'id_familia': datos_fila['id_familia'],
                    'fecha_alta': datos_fila['fecha_alta'],
                    'fecha_baja': datos_fila['fecha_baja'],
                    'numero_socio': datos_fila['numero_socio']
                }
                registros_validos.append(registro)

        return render_template('importacion/previsualizacion.html',
                             validos=registros_validos,
                             invalidos=registros_invalidos,
                             total=len(df))

    return render_template('importacion/index.html', form=form)


@importacion_bp.route('/confirmar', methods=['POST'])
@requiere_editar('importacion')
def confirmar():
    import json
    empresa = current_empresa()
    if not empresa:
        flash('Primero debes crear un club.', 'warning')
        return redirect(url_for('main.index'))

    validos_json = request.form.get('validos_json', '[]')
    registros_validos = json.loads(validos_json)
    if not registros_validos:
        flash('No hay registros válidos para importar.', 'warning')
        return redirect(url_for('importacion.index'))

    importados = 0
    errores_importacion = []

    for registro in registros_validos:
        try:
            with db.session.begin_nested():
                if not registro.get('numero_socio'):
                    numero_socio = SocioService.generar_numero_socio(
                        empresa.id, registro.get('id_familia')
                    )
                else:
                    numero_socio = registro['numero_socio']
                    if Socio.query.filter_by(
                        numero_socio=numero_socio, id_empresa=empresa.id
                    ).first():
                        raise ValueError(
                            f"Número de socio {numero_socio} ya existe."
                        )

                fecha_nac = registro.get('fecha_nacimiento')
                if fecha_nac and isinstance(fecha_nac, str):
                    try:
                        fecha_nac = datetime.strptime(fecha_nac, '%Y-%m-%d').date()
                    except ValueError:
                        fecha_nac = None

                fecha_alta = registro.get('fecha_alta')
                if fecha_alta and isinstance(fecha_alta, str):
                    try:
                        fecha_alta = datetime.strptime(fecha_alta, '%Y-%m-%d %H:%M:%S')
                    except ValueError:
                        try:
                            fecha_alta = datetime.strptime(fecha_alta, '%Y-%m-%d')
                        except ValueError:
                            fecha_alta = datetime.utcnow()
                else:
                    fecha_alta = fecha_alta or datetime.utcnow()

                fecha_baja = registro.get('fecha_baja')
                if fecha_baja and isinstance(fecha_baja, str):
                    try:
                        fecha_baja = datetime.strptime(fecha_baja, '%Y-%m-%d %H:%M:%S')
                    except ValueError:
                        try:
                            fecha_baja = datetime.strptime(fecha_baja, '%Y-%m-%d')
                        except ValueError:
                            fecha_baja = None
                else:
                    fecha_baja = fecha_baja or None

                nombre_limpio = registro['nombre'].strip().title()
                apellido_limpio = registro['apellido'].strip().title()

                socio = Socio(
                    numero_socio=numero_socio,
                    nombre=nombre_limpio,
                    apellido=apellido_limpio,
                    tipo_documento=registro['tipo_documento'],
                    nro_documento=registro['nro_documento'],
                    fecha_nacimiento=fecha_nac,
                    email=registro.get('email'),
                    telefono=registro.get('telefono'),
                    calle=registro.get('calle'),
                    altura=registro.get('altura'),
                    ciudad=registro.get('ciudad'),
                    id_tipo_socio=registro['id_tipo_socio'],
                    id_categoria_socio=registro['id_categoria_socio'],
                    id_cobrador=registro.get('id_cobrador'),
                    observaciones=registro.get('observaciones'),
                    id_familia=registro.get('id_familia'),
                    id_empresa=empresa.id,
                    fecha_alta=fecha_alta,
                    fecha_baja=fecha_baja,
                )
                db.session.add(socio)
                importados += 1
        except Exception as e:
            errores_importacion.append(
                f"Error al importar socio {registro.get('apellido', '')}, "
                f"{registro.get('nombre', '')}: {str(e)}"
            )

    try:
        db.session.flush()
        auditar(
            'importar', 'Socio', None,
            nota=(
                f'Importación masiva: {importados} socios nuevos, '
                f'{len(errores_importacion)} errores'
            ),
        )
        db.session.commit()
        flash(f'Se importaron {importados} socios correctamente.', 'success')
        if errores_importacion:
            for error in errores_importacion:
                flash(error, 'warning')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al guardar los datos: {str(e)}', 'danger')

    return redirect(url_for('socios.listar'))


@importacion_bp.route('/descargar-reporte', methods=['POST'])
@requiere_ver('importacion')
def descargar_reporte():
    import json
    invalidos_json = request.form.get('invalidos_json', '[]')
    invalidos = json.loads(invalidos_json)
    if not invalidos:
        flash('No hay registros inválidos para descargar.', 'warning')
        return redirect(url_for('importacion.index'))

    data = []
    for inv in invalidos:
        row = inv['datos'].copy()
        if 'fecha_alta' in row and row['fecha_alta'] is not None:
            row['fecha_alta'] = str(row['fecha_alta'])
        if 'fecha_baja' in row and row['fecha_baja'] is not None:
            row['fecha_baja'] = str(row['fecha_baja'])
        row['errores'] = ', '.join(inv['errores'])
        row['fila'] = inv['fila']
        data.append(row)

    df = pd.DataFrame(data)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Errores')
    output.seek(0)

    return send_file(
        output,
        download_name='errores_importacion.xlsx',
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )