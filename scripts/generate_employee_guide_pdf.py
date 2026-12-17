import os
import sys

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    KeepTogether,
    PageBreak,
)
from reportlab.pdfgen import canvas


class EmployeeNumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_header_footer(num_pages)
            super().showPage()
        super().save()

    def draw_header_footer(self, page_count):
        self.saveState()
        
        # Header (pages 2+)
        if self._pageNumber > 1:
            self.setFont("Helvetica-Bold", 8)
            self.setFillColor(colors.HexColor("#0f1d2d"))
            self.drawString(45, 805, "PERSY RUTAS")
            self.setFont("Helvetica", 8)
            self.setFillColor(colors.HexColor("#64748b"))
            self.drawString(110, 805, "|  Manual Operativo Interno — Gestión Integral de Rutas")
            
            self.setStrokeColor(colors.HexColor("#e2e8f0"))
            self.setLineWidth(0.75)
            self.line(45, 797, 550, 797)
        
        # Footer (all pages)
        self.setStrokeColor(colors.HexColor("#e2e8f0"))
        self.setLineWidth(0.75)
        self.line(45, 40, 550, 40)
        
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748b"))
        self.drawString(45, 28, "PERSYCOM · Logística y Distribución — Uso Interno")
        
        page_str = f"Página {self._pageNumber} de {page_count}"
        self.drawRightString(550, 28, page_str)
        
        self.restoreState()


def generate_employee_guide_pdf(output_path: str):
    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=45,
        rightMargin=45,
        topMargin=55,
        bottomMargin=55,
    )

    styles = getSampleStyleSheet()

    brand_dark = colors.HexColor("#0f1d2d")
    brand_red = colors.HexColor("#e42313")
    text_dark = colors.HexColor("#1e293b")
    text_muted = colors.HexColor("#64748b")
    border_color = colors.HexColor("#cbd5e1")
    light_bg = colors.HexColor("#f8fafc")
    header_bg = colors.HexColor("#f1f5f9")

    title_style = ParagraphStyle(
        "DocTitle",
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=brand_dark,
        spaceAfter=4,
    )
    
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        fontName="Helvetica",
        fontSize=11,
        leading=15,
        textColor=brand_red,
        fontStyle="Bold",
        spaceAfter=12,
    )

    h1_style = ParagraphStyle(
        "H1",
        fontName="Helvetica-Bold",
        fontSize=12.5,
        leading=16,
        textColor=brand_dark,
        spaceBefore=12,
        spaceAfter=6,
    )

    h2_style = ParagraphStyle(
        "H2",
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=13.5,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=8,
        spaceAfter=4,
    )

    body = ParagraphStyle(
        "Body",
        fontName="Helvetica",
        fontSize=8.5,
        leading=12.5,
        textColor=text_dark,
        spaceAfter=5,
    )

    body_bold = ParagraphStyle(
        "BodyBold",
        parent=body,
        fontName="Helvetica-Bold",
    )

    callout_p = ParagraphStyle(
        "Callout",
        fontName="Helvetica",
        fontSize=8.5,
        leading=12.5,
        textColor=colors.HexColor("#0f172a"),
    )

    th_style = ParagraphStyle(
        "TH",
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10.5,
        textColor=colors.HexColor("#334155"),
    )

    td_style = ParagraphStyle(
        "TD",
        fontName="Helvetica",
        fontSize=8,
        leading=10.5,
        textColor=text_dark,
    )

    td_bold = ParagraphStyle(
        "TDBold",
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10.5,
        textColor=text_dark,
    )

    story = []

    # ====================================================
    # PÁGINA 1: Portada, Flujo Diario y Pendientes
    # ====================================================
    banner_data = [
        [
            Paragraph("<b>PERSY RUTAS</b>", ParagraphStyle("Brand", fontName="Helvetica-Bold", fontSize=18, leading=20, textColor=colors.white)),
            Paragraph("MANUAL DE OPERACIONES · EQUIPO INTERNO", ParagraphStyle("BrandSub", fontName="Helvetica-Bold", fontSize=9, leading=11, textColor=colors.HexColor("#fca5a5"), alignment=2)),
        ]
    ]
    banner_table = Table(banner_data, colWidths=[240, 265])
    banner_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), brand_dark),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("LINEBELOW", (0, 0), (-1, -1), 3, brand_red),
    ]))
    story.append(banner_table)
    story.append(Spacer(1, 10))

    story.append(Paragraph("Manual de Operaciones del Personal", title_style))
    story.append(Paragraph("Guía completa de gestión de pedidos, rutas, transportes, automatizaciones e incidencias", subtitle_style))

    intro_p = Paragraph(
        "<b>PERSY RUTAS</b> es el núcleo central para la planificación logística, expedición y control de entregas de la empresa. "
        "Permite gestionar de forma unificada la importación automatizada de pedidos (Univers y PDFs), creación de pedidos manuales, "
        "optimización de rutas de reparto con cálculo de distancias, hojas de ruta para conductores y comunicación transparente en tiempo real con clientes.",
        callout_p,
    )
    t_intro = Table([[intro_p]], colWidths=[505])
    t_intro.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), light_bg),
        ("BORDER", (0, 0), (-1, -1), 1, border_color),
        ("LINELEFT", (0, 0), (-1, -1), 4, brand_red),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
    ]))
    story.append(t_intro)
    story.append(Spacer(1, 8))

    # Sección 1: Flujo Diario
    story.append(Paragraph("1. Flujo de Trabajo Diario (Checklist Operativo)", h1_style))
    flow_steps = [
        [
            Paragraph("<b>Paso 1</b>", td_bold),
            Paragraph("<b>Revisar 'Procesados':</b> Verificar que la automatización de Univers ha descargado e importado los pedidos del día sin incidencias.", td_style),
        ],
        [
            Paragraph("<b>Paso 2</b>", td_bold),
            Paragraph("<b>Bandeja 'Pendientes':</b> Asignar fecha de ruta a los pedidos entrantes. Priorizar los que tengan la etiqueta <b>FECHAR</b>.", td_style),
        ],
        [
            Paragraph("<b>Paso 3</b>", td_bold),
            Paragraph("<b>Planificador:</b> Consultar el calendario mensual y abrir las rutas programadas para el día o la semana.", td_style),
        ],
        [
            Paragraph("<b>Paso 4</b>", td_bold),
            Paragraph("<b>Ruta del Día:</b> Ajustar el orden de paradas, calcular tiempos/km, marcar si es 'Contratado' y pulsar <b>Guardar orden</b>.", td_style),
        ],
        [
            Paragraph("<b>Paso 5</b>", td_bold),
            Paragraph("<b>Generar Hojas de Chofer:</b> Imprimir o exportar la <i>Hoja de Carga</i> y la <i>Hoja de Seguimiento</i> para el conductor.", td_style),
        ],
        [
            Paragraph("<b>Paso 6</b>", td_bold),
            Paragraph("<b>Cierre de Entregas:</b> Conforme los transportistas confirman el reparto, usar <b>Marcar entregados</b> (esto actualiza en verde la vista de Univers).", td_style),
        ],
    ]
    t_flow = Table(flow_steps, colWidths=[50, 455])
    t_flow.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_flow)
    story.append(Spacer(1, 8))

    # Sección 2: Pendientes
    story.append(Paragraph("2. Bandeja de Pendientes (/queue)", h1_style))
    story.append(Paragraph(
        "En esta pestaña se concentran todos los pedidos importados o creados que todavía no tienen asignada una fecha de salida/ruta. "
        "Permite seleccionar varios pedidos mediante casillas de verificación para asignarles fecha de ruta masivamente o asignarlos a una ruta ya creada.",
        body,
    ))

    badges_data = [
        [
            Paragraph("<b>Distintivo / Pastilla</b>", th_style),
            Paragraph("<b>Significado y Acción Requerida</b>", th_style),
        ],
        [
            Paragraph("<font color='#d97706'><b>FECHAR</b></font>", td_bold),
            Paragraph("El pedido ya no aparece en el listado activo de Univers (ha sido liberado/expedido). <b>Acción:</b> Debe asignarse a una ruta de inmediato.", td_style),
        ],
        [
            Paragraph("<font color='#2563eb'><b>Pendiente</b></font>", td_bold),
            Paragraph("Pedido pendiente de planificar. Está en almacén o en preparación.", td_style),
        ],
        [
            Paragraph("<font color='#475569'><b>Info / +Info</b></font>", td_bold),
            Paragraph("Notas específicas del pedido o del cliente (condiciones de entrega, avisos de horario, etc.).", td_style),
        ],
    ]
    t_badges = Table(badges_data, colWidths=[120, 385])
    t_badges.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_badges)

    story.append(PageBreak())

    # ====================================================
    # PÁGINA 2: Planificador Mensual y Ruta del Día
    # ====================================================
    story.append(Paragraph("3. Planificador Mensual (/planner)", h1_style))
    story.append(Paragraph(
        "El planificador ofrece una vista de calendario mensual de todas las expediciones. Permite visualizar la carga de trabajo semanal "
        "y detectar cuellos de botella de un solo vistazo.",
        body,
    ))

    plan_table_data = [
        [
            Paragraph("<b>Indicador</b>", th_style),
            Paragraph("<b>Descripción</b>", th_style),
        ],
        [
            Paragraph("<font color='#dc2626'><b>Ruta en ROJO</b></font>", td_bold),
            Paragraph("Ruta pendiente de ejecución o en preparación.", td_style),
        ],
        [
            Paragraph("<font color='#2563eb'><b>Ruta en AZUL (Contratado)</b></font>", td_bold),
            Paragraph("Ruta asignada a un transportista externo / contratado.", td_style),
        ],
        [
            Paragraph("<font color='#16a34a'><b>Ruta en VERDE</b></font>", td_bold),
            Paragraph("Ruta en la que todos los pedidos han sido entregados con éxito.", td_style),
        ],
        [
            Paragraph("<font color='#9333ea'><b>Badge '450+ cm'</b></font>", td_bold),
            Paragraph("Alerta crítica: la ruta contiene bultos extralargos que requieren vehículo adaptado.", td_style),
        ],
        [
            Paragraph("<b>Botón 'Excel mes'</b>", td_bold),
            Paragraph("Descarga un informe completo en Excel con todas las rutas del mes y un bloque separado para envíos de <b>AGENCIA</b>.", td_style),
        ],
    ]
    t_plan = Table(plan_table_data, colWidths=[140, 365])
    t_plan.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_plan)
    story.append(Spacer(1, 8))

    story.append(Paragraph("4. Gestión Operativa de la 'Ruta del Día'", h1_style))
    story.append(Paragraph(
        "Al pulsar sobre cualquier ruta se accede al panel de control específico del viaje. Es la herramienta principal para la preparación de los repartos:",
        body,
    ))

    route_tools = [
        [
            Paragraph("<b>Funcionalidad</b>", th_style),
            Paragraph("<b>Cómo se utiliza y utilidad práctica</b>", th_style),
        ],
        [
            Paragraph("<b>Ordenación de Paradas</b>", td_bold),
            Paragraph("Permite arrastrar las filas o modificar la numeración de posición para secuenciar las entregas. <b>Regla:</b> Pulsar siempre <b>Guardar orden</b> tras realizar cambios.", td_style),
        ],
        [
            Paragraph("<b>Cálculo de Distancias (OSRM)</b>", td_bold),
            Paragraph("El sistema geocodifica automáticamente las direcciones y calcula los kilómetros acumulados y tiempo estimado entre paradas y regreso a base.", td_style),
        ],
        [
            Paragraph("<b>Día y Hora de Paso</b>", td_bold),
            Paragraph("Asignación de código de día (L, M, X, J, V) y franja horaria prevista que luego se refleja en las hojas de reparto y en el portal de Univers.", td_style),
        ],
        [
            Paragraph("<b>Casillas 'ALB' y 'CONTRATADO'</b>", td_bold),
            Paragraph("Control administrativo del albarán y marcado del porte como contratado con agencia o autónomo.", td_style),
        ],
        [
            Paragraph("<b>Mover Pedidos / Ruta</b>", td_bold),
            Paragraph("Herramientas para desplazar pedidos seleccionados a otra fecha o mover una ruta entera si se aplaza el viaje.", td_style),
        ],
        [
            Paragraph("<b>Marcar entregados</b>", td_bold),
            Paragraph("Seleccione pedidos y pulse <b>Marcar entregados</b> indicando fecha. Esto marca el pedido como finalizado y lo ilumina en verde en Univers.", td_style),
        ],
    ]
    t_rtools = Table(route_tools, colWidths=[130, 375])
    t_rtools.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_rtools)
    story.append(Spacer(1, 8))

    story.append(Paragraph("Hojas de Impresión para el Conductor y Almacén:", h2_style))
    sheets_info = [
        [
            Paragraph("<b>Hoja de Carga:</b> Listado ordenado de bultos y dimensiones para que el equipo de almacén estibe el camión en orden inverso a la entrega.", td_style),
        ],
        [
            Paragraph("<b>Hoja de Seguimiento:</b> Documento para el chofer con clientes, direcciones completas, teléfonos de contacto, observaciones y firmas.", td_style),
        ],
        [
            Paragraph("<b>Hoja de Contabilidad:</b> Resumen con albaranes, importes HT, costes de agencia y control de portes.", td_style),
        ],
    ]
    t_sheets = Table(sheets_info, colWidths=[505])
    t_sheets.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_sheets)

    story.append(PageBreak())

    # ====================================================
    # PÁGINA 3: Ingesta de Pedidos y Asistente WhatsApp
    # ====================================================
    story.append(Paragraph("5. Automatización e Ingesta de Pedidos (/processed)", h1_style))
    story.append(Paragraph(
        "El sistema incorpora un robot automatizado que se conecta con la plataforma de Univers para descargar e importar los pedidos sin intervención manual:",
        body,
    ))

    auto_data = [
        [
            Paragraph("<b>Parámetro</b>", th_style),
            Paragraph("<b>Comportamiento y Reglas</b>", th_style),
        ],
        [
            Paragraph("<b>Frecuencia y Horario</b>", td_bold),
            Paragraph("Se ejecuta automáticamente cada <b>30 minutos</b> dentro de la franja horaria de <b>06:30 a 16:00</b>.", td_style),
        ],
        [
            Paragraph("<b>Procesado de PDFs</b>", td_bold),
            Paragraph("Descarga el PDF de albaranes, lo analiza en <i>pdf_inbox</i> y mueve el archivo procesado a <i>pdf_processed</i>.", td_style),
        ],
        [
            Paragraph("<b>Botón 'Ejecutar ahora'</b>", td_bold),
            Paragraph("Permite forzar una sincronización manual inmediata en cualquier momento sin esperar al siguiente ciclo automático.", td_style),
        ],
        [
            Paragraph("<b>Bandeja de Errores</b>", td_bold),
            Paragraph("Si un PDF presenta un formato corrupto o datos incompletos se traslada a <i>pdf_error</i> para su revisión.", td_style),
        ],
    ]
    t_auto = Table(auto_data, colWidths=[120, 385])
    t_auto.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_auto)
    story.append(Spacer(1, 8))

    story.append(Paragraph("6. Alta Manual de Pedidos y Asistente WhatsApp (/order/new)", h1_style))
    story.append(Paragraph(
        "Para pedidos no procedentes de PDF (avisos telefónicos, urgencias, pedidos directos), se utiliza el formulario de alta manual. "
        "Cuenta con un analizador inteligente de textos en el campo <b>PDO.</b> (con icono WhatsApp):",
        body,
    ))

    wa_box = [
        [
            Paragraph("<b>¿Cómo usar el Asistente rápido de WhatsApp?</b>", ParagraphStyle("WABoxTitle", fontName="Helvetica-Bold", fontSize=9, textColor=colors.HexColor("#166534"))),
        ],
        [
            Paragraph(
                "1. Copie el mensaje de texto tal cual se recibe en WhatsApp. Por ejemplo:<br/>"
                "&nbsp;&nbsp;&nbsp;&nbsp;<b>BRISOFLEX PX260742 2B</b> &nbsp;&nbsp;o&nbsp;&nbsp; <b>PX260742 BRISOFLEX 2 Bultos</b><br/>"
                "2. Péguelo en el campo <b>PDO.</b> y pulse el botón <b>Interpretar</b>.<br/>"
                "3. El sistema extrae el número de pedido, reconoce el cliente, busca su dirección y teléfono en la base de datos "
                "y crea automáticamente las líneas con el número de bultos indicado.<br/>"
                "4. Si el cliente es nuevo, el sistema marcará los campos con <i>METER EN MANUAL</i> para completarlos y guardarlos en el fichero general.",
                callout_p,
            ),
        ],
    ]
    t_wa = Table(wa_box, colWidths=[505])
    t_wa.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0fdf4")),
        ("BORDER", (0, 0), (-1, -1), 1, colors.HexColor("#bbf7d0")),
        ("LINELEFT", (0, 0), (-1, -1), 4, colors.HexColor("#16a34a")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(t_wa)
    story.append(Spacer(1, 8))

    story.append(Paragraph("7. Clientes y Ficha Histórica (/clients)", h1_style))
    story.append(Paragraph(
        "En la sección de clientes se mantiene la base de datos de destinatarios habituales. Desde aquí se pueden actualizar direcciones, "
        "teléfonos de contacto de obra o almacén, notas de entrega ('+Info') y pulsar en <b>Pdos</b> para auditar todo el histórico de entregas realizadas a ese cliente.",
        body,
    ))

    story.append(PageBreak())

    # ====================================================
    # PÁGINA 4: Incidencias, Estadísticas y Administración
    # ====================================================
    story.append(Paragraph("8. Módulo de Incidencias (/incidents)", h1_style))
    story.append(Paragraph(
        "Cualquier eventualidad ocurrida en el reparto (cliente ausente, dirección inaccesible para tráiler, bulto dañado o mercancía rechazada) "
        "debe registrarse en este módulo para garantizar la trazabilidad:",
        body,
    ))

    inc_data = [
        [
            Paragraph("<b>Paso</b>", th_style),
            Paragraph("<b>Acción a realizar</b>", th_style),
        ],
        [
            Paragraph("<b>Registro</b>", td_bold),
            Paragraph("Indicar el número de pedido, tipo de problema y una descripción detallada de lo sucedido.", td_style),
        ],
        [
            Paragraph("<b>Visualización</b>", td_bold),
            Paragraph("El pedido afectado mostrará un aviso visual destacado en las listas de pedidos y rutas.", td_style),
        ],
        [
            Paragraph("<b>Resolución</b>", td_bold),
            Paragraph("Una vez acordada la segunda entrega o sustitución, se actualiza el estado de la incidencia hasta su cierre.", td_style),
        ],
    ]
    t_inc = Table(inc_data, colWidths=[90, 415])
    t_inc.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_inc)
    story.append(Spacer(1, 8))

    story.append(Paragraph("9. Estadísticas y Control de Costes (/statistics, /transport)", h1_style))
    story.append(Paragraph(
        "Para usuarios con permisos de datos sensibles, el portal ofrece cuadros de mando con KPIs de rendimiento: porcentaje de entregas a tiempo, "
        "volumen de bultos movidos, facturación HT y comparativa de costes entre transporte propio y agencias externas contratadas.",
        body,
    ))

    story.append(Paragraph("10. Administración, Roles y Seguridad (/admin)", h1_style))
    user_roles_data = [
        [
            Paragraph("<b>Rol</b>", th_style),
            Paragraph("<b>Permisos y Alcance de Acceso</b>", th_style),
        ],
        [
            Paragraph("<b>admin</b>", td_bold),
            Paragraph("Control total: gestión de usuarios, auditoría de actividad, backups y restauración, configuración global.", td_style),
        ],
        [
            Paragraph("<b>staff / empleado</b>", td_bold),
            Paragraph("Acceso operativo a rutas, pedidos, clientes, incidencias y generación de hojas de viaje.", td_style),
        ],
        [
            Paragraph("<b>univers</b>", td_bold),
            Paragraph("Acceso exclusivo al portal de cliente (/univers) con visión limitada a sus rutas de la semana y estado de entrega.", td_style),
        ],
    ]
    t_roles = Table(user_roles_data, colWidths=[100, 405])
    t_roles.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_roles)
    story.append(Spacer(1, 8))

    story.append(Paragraph("11. Buenas Prácticas y Consejos Rápidos", h1_style))
    tips = [
        Paragraph("• <b>Guardar siempre el orden:</b> Si cambia el orden de las paradas en una ruta, recuerde pulsar 'Guardar orden' antes de salir de la pantalla.", body),
        Paragraph("• <b>Entregas con fecha:</b> Al pulsar 'Marcar entregados', asegúrese de indicar la fecha real de entrega para mantener las estadísticas fiables.", body),
        Paragraph("• <b>Buscador rápido:</b> En el encabezado superior puede teclear cualquier número de pedido, cliente o referencia para abrir su ficha al instante.", body),
        Paragraph("• <b>Copias de seguridad:</b> Los backups automáticos se generan diariamente en el servidor conservando datos y archivos PDF.", body),
    ]
    for tip in tips:
        story.append(tip)

    doc.build(story, canvasmaker=EmployeeNumberedCanvas)
    print(f"Guía de empleado generada en: {output_path}")


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "GUIA_OPERATIVA_PERSY_RUTAS_EMPLEADOS.pdf"
    generate_employee_guide_pdf(out)
