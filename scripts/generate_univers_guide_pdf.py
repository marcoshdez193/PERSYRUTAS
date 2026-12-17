import os
import sys
from datetime import datetime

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
    HRFlowable,
)
from reportlab.pdfgen import canvas


class NumberedCanvas(canvas.Canvas):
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
            self.drawString(110, 805, "|  Guía de Usuario — Portal Univers")
            
            self.setStrokeColor(colors.HexColor("#e2e8f0"))
            self.setLineWidth(0.75)
            self.line(45, 797, 550, 797)
        
        # Footer (all pages)
        self.setStrokeColor(colors.HexColor("#e2e8f0"))
        self.setLineWidth(0.75)
        self.line(45, 42, 550, 42)
        
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748b"))
        self.drawString(45, 30, "PERSYCOM · Logística y Distribución")
        
        page_str = f"Página {self._pageNumber} de {page_count}"
        self.drawRightString(550, 30, page_str)
        
        self.restoreState()


def generate_guide_pdf(output_path: str):
    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=45,
        rightMargin=45,
        topMargin=55,
        bottomMargin=55,
    )

    styles = getSampleStyleSheet()

    # Custom styles
    brand_dark = colors.HexColor("#0f1d2d")
    brand_red = colors.HexColor("#e42313")
    text_dark = colors.HexColor("#1e293b")
    text_muted = colors.HexColor("#64748b")
    green_dark = colors.HexColor("#166534")
    green_bg = colors.HexColor("#e6f9ed")
    border_color = colors.HexColor("#cbd5e1")

    title_style = ParagraphStyle(
        "DocTitle",
        fontName="Helvetica-Bold",
        fontSize=24,
        leading=28,
        textColor=brand_dark,
        spaceAfter=4,
    )
    
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        fontName="Helvetica",
        fontSize=12,
        leading=16,
        textColor=brand_red,
        fontStyle="Bold",
        spaceAfter=14,
    )

    h1_style = ParagraphStyle(
        "Heading1_Custom",
        fontName="Helvetica-Bold",
        fontSize=14,
        leading=18,
        textColor=brand_dark,
        spaceBefore=14,
        spaceAfter=8,
    )

    h2_style = ParagraphStyle(
        "Heading2_Custom",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=15,
        textColor=brand_dark,
        spaceBefore=8,
        spaceAfter=4,
    )

    body_style = ParagraphStyle(
        "Body_Custom",
        fontName="Helvetica",
        fontSize=9.5,
        leading=14,
        textColor=text_dark,
        spaceAfter=6,
    )

    body_bold = ParagraphStyle(
        "Body_Bold",
        parent=body_style,
        fontName="Helvetica-Bold",
    )

    callout_text = ParagraphStyle(
        "CalloutText",
        fontName="Helvetica",
        fontSize=9,
        leading=13.5,
        textColor=colors.HexColor("#0f172a"),
    )

    table_header_style = ParagraphStyle(
        "TableHeader",
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#334155"),
    )

    table_cell_style = ParagraphStyle(
        "TableCell",
        fontName="Helvetica",
        fontSize=8.5,
        leading=11.5,
        textColor=text_dark,
    )

    table_cell_bold = ParagraphStyle(
        "TableCellBold",
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11.5,
        textColor=text_dark,
    )

    story = []

    # ----------------------------------------------------
    # Header Banner / Title
    # ----------------------------------------------------
    banner_data = [
        [
            Paragraph("<b>PERSY RUTAS</b>", ParagraphStyle("Brand", fontName="Helvetica-Bold", fontSize=18, leading=20, textColor=colors.white)),
            Paragraph("PORTAL DE CLIENTE · UNIVERS", ParagraphStyle("BrandSub", fontName="Helvetica-Bold", fontSize=10, leading=12, textColor=colors.HexColor("#fca5a5"), alignment=2)),
        ]
    ]
    banner_table = Table(banner_data, colWidths=[250, 255])
    banner_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), brand_dark),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 12),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
        ("LEFTPADDING", (0, 0), (-1, -1), 16),
        ("RIGHTPADDING", (0, 0), (-1, -1), 16),
        ("LINEBELOW", (0, 0), (-1, -1), 3, brand_red),
    ]))
    story.append(banner_table)
    story.append(Spacer(1, 14))

    # Main Document Header
    story.append(Paragraph("Manual de Uso del Portal de Rutas", title_style))
    story.append(Paragraph("Guía rápida para el seguimiento de rutas, pedidos y entregas en tiempo real", subtitle_style))

    # Intro Callout
    intro_p = Paragraph(
        "<b>Bienvenido a PERSY RUTAS.</b> Este portal web privado permite al equipo de <b>Univers</b> consultar de forma autónoma "
        "las rutas de transporte programadas cada semana, conocer al detalle los pedidos asignados (dirección, medidas, bultos y franjas) "
        "y verificar en tiempo real los pedidos que ya han sido entregados por nuestro equipo.",
        callout_text,
    )
    intro_table = Table([[intro_p]], colWidths=[505])
    intro_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("BORDER", (0, 0), (-1, -1), 1, border_color),
        ("LINELEFT", (0, 0), (-1, -1), 4, brand_red),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
    ]))
    story.append(intro_table)
    story.append(Spacer(1, 12))

    # ----------------------------------------------------
    # Sección 1: Acceso al Portal
    # ----------------------------------------------------
    story.append(Paragraph("1. Acceso a la Plataforma", h1_style))
    story.append(Paragraph(
        "El acceso se realiza mediante navegador web (Chrome, Firefox, Edge o Safari) sin necesidad de instalar ninguna aplicación:",
        body_style,
    ))

    access_steps = [
        [
            Paragraph("<b>Paso 1</b>", table_cell_bold),
            Paragraph("Abrir el enlace: <b>https://persyrutas.persycom.com</b>", table_cell_style),
        ],
        [
            Paragraph("<b>Paso 2</b>", table_cell_bold),
            Paragraph("Introducir su <b>Usuario</b> y <b>Contraseña</b> asignados.", table_cell_style),
        ],
        [
            Paragraph("<b>Paso 3</b>", table_cell_bold),
            Paragraph("Hacer clic en <b>Iniciar sesión</b>. Accederá directamente a su panel personalizado de Univers.", table_cell_style),
        ],
    ]
    t_access = Table(access_steps, colWidths=[65, 440])
    t_access.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ffffff")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(t_access)
    story.append(Spacer(1, 12))

    # ----------------------------------------------------
    # Sección 2: Pantalla Principal (Rutas de la Semana)
    # ----------------------------------------------------
    story.append(Paragraph("2. Pantalla Principal: Rutas de la Semana", h1_style))
    story.append(Paragraph(
        "Nada más identificarse, el sistema muestra la vista <b>Rutas de esta semana</b> con el intervalo de fechas de lunes a domingo. "
        "En esta pantalla se muestran las tarjetas de todas las rutas activas que contienen pedidos de Univers:",
        body_style,
    ))

    route_card_data = [
        [
            Paragraph("<b>Elemento</b>", table_header_style),
            Paragraph("<b>Descripción</b>", table_header_style),
        ],
        [
            Paragraph("<b>Fecha (DD/MM)</b>", table_cell_bold),
            Paragraph("Día programado para la salida y ejecución de la ruta.", table_cell_style),
        ],
        [
            Paragraph("<b>Nombre de Ruta</b>", table_cell_bold),
            Paragraph("Destino o zona asignada (p. ej. <i>FRANCIA</i>, <i>LEVANTE</i>, <i>ANDALUCÍA</i>).", table_cell_style),
        ],
        [
            Paragraph("<b>Contador</b>", table_cell_bold),
            Paragraph("Número de pedidos de Univers planificados en ese viaje.", table_cell_style),
        ],
        [
            Paragraph("<b>Botón 'Abrir'</b>", table_cell_bold),
            Paragraph("Pulse este botón para entrar al listado detallado de pedidos de la ruta seleccionada.", table_cell_style),
        ],
    ]
    t_routes = Table(route_card_data, colWidths=[120, 385])
    t_routes.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(t_routes)
    story.append(Spacer(1, 14))

    # ----------------------------------------------------
    # Sección 3: Detalle de Ruta y Columnas de Pedidos
    # ----------------------------------------------------
    story.append(Paragraph("3. Detalle de Ruta y Listado de Pedidos", h1_style))
    story.append(Paragraph(
        "Al abrir una ruta específica, encontrará la información completa de entrega organizada en una tabla clara y navegable:",
        body_style,
    ))

    columns_data = [
        [
            Paragraph("<b>Columna</b>", table_header_style),
            Paragraph("<b>Información que contiene</b>", table_header_style),
        ],
        [
            Paragraph("<b>CLIENTE</b>", table_cell_bold),
            Paragraph("Nombre o razón social del cliente destinatario final.", table_cell_style),
        ],
        [
            Paragraph("<b>DIRECCIÓN</b>", table_cell_bold),
            Paragraph("Dirección de entrega física junto con el código postal y la localidad.", table_cell_style),
        ],
        [
            Paragraph("<b>TELÉFONO</b>", table_cell_bold),
            Paragraph("Número de contacto registrado para la coordinación de la entrega.", table_cell_style),
        ],
        [
            Paragraph("<b>PEDIDO</b>", table_cell_bold),
            Paragraph("Número identificativo de albarán/pedido en Univers.", table_cell_style),
        ],
        [
            Paragraph("<b>BULT</b>", table_cell_bold),
            Paragraph("Cantidad de bultos asociados a cada línea o al conjunto del pedido.", table_cell_style),
        ],
        [
            Paragraph("<b>L / AN / AL</b>", table_cell_bold),
            Paragraph("Dimensiones de los bultos (Largo, Ancho y Alto en centímetros).", table_cell_style),
        ],
        [
            Paragraph("<b>DÍA / HORA</b>", table_cell_bold),
            Paragraph("Día de paso previsto (código de día: L, M, X, J, V) y hora estimada programada.", table_cell_style),
        ],
        [
            Paragraph("<b>OBSERVACIONES</b>", table_cell_bold),
            Paragraph("Instrucciones especiales de reparto o descarga (ej. '2 en 1', requerimientos especiales).", table_cell_style),
        ],
    ]
    t_columns = Table(columns_data, colWidths=[110, 395])
    t_columns.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(t_columns)
    story.append(Spacer(1, 14))

    # ----------------------------------------------------
    # Sección 4: Estados y Pedidos Entregados (Verde)
    # ----------------------------------------------------
    story.append(Paragraph("4. Estado de Entrega en Tiempo Real", h1_style))
    story.append(Paragraph(
        "El portal refleja el estado de los pedidos sincronizado directamente con la operativa de transporte:",
        body_style,
    ))

    status_data = [
        [
            Paragraph("<b>Estado</b>", table_header_style),
            Paragraph("<b>Aspecto visual</b>", table_header_style),
            Paragraph("<b>Significado</b>", table_header_style),
        ],
        [
            Paragraph("<b>ENTREGADO</b>", ParagraphStyle("DelivBadge", fontName="Helvetica-Bold", fontSize=9, textColor=green_dark)),
            Paragraph("<font color='#166534'><b>Fila completa en VERDE</b><br/>Etiqueta [ENTREGADO]</font>", table_cell_style),
            Paragraph("El pedido ya ha sido entregado al cliente en destino por nuestro conductor/agencia.", table_cell_style),
        ],
        [
            Paragraph("<b>EN REPARTO / PENDIENTE</b>", table_cell_bold),
            Paragraph("Fila estándar blanca/gris", table_cell_style),
            Paragraph("El pedido está programado o en tránsito en el camión, pendiente de entrega.", table_cell_style),
        ],
    ]
    t_status = Table(status_data, colWidths=[115, 140, 250])
    t_status.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (0, 1), (-1, 1), green_bg),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(t_status)
    story.append(Spacer(1, 10))

    tip_text = Paragraph(
        "<b>Nota de actualización:</b> La información del estado de entrega se actualiza de forma inmediata "
        "conforme se van completando las entregas en la ruta. No es necesario realizar ninguna acción manual.",
        callout_text,
    )
    t_tip = Table([[tip_text]], colWidths=[505])
    t_tip.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0fdf4")),
        ("BORDER", (0, 0), (-1, -1), 1, colors.HexColor("#bbf7d0")),
        ("LINELEFT", (0, 0), (-1, -1), 4, colors.HexColor("#16a34a")),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
    ]))
    story.append(t_tip)
    story.append(Spacer(1, 14))

    # ----------------------------------------------------
    # Sección 5: Botones y Navegación
    # ----------------------------------------------------
    story.append(Paragraph("5. Navegación y Cierre de Sesión", h1_style))

    nav_data = [
        [
            Paragraph("<b>Botón</b>", table_header_style),
            Paragraph("<b>Ubicación</b>", table_header_style),
            Paragraph("<b>Función</b>", table_header_style),
        ],
        [
            Paragraph("<b>Volver a las rutas</b>", table_cell_bold),
            Paragraph("Cabecera superior izquierda del detalle de ruta", table_cell_style),
            Paragraph("Regresa al listado semanal de rutas para consultar otro viaje o día.", table_cell_style),
        ],
        [
            Paragraph("<b>Desconectarse</b>", table_cell_bold),
            Paragraph("Barra superior oscura a la derecha", table_cell_style),
            Paragraph("Cierra la sesión de usuario de forma segura al finalizar la jornada.", table_cell_style),
        ],
    ]
    t_nav = Table(nav_data, colWidths=[120, 160, 225])
    t_nav.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(t_nav)
    story.append(Spacer(1, 14))

    # ----------------------------------------------------
    # Sección 6: Soporte y Dudas
    # ----------------------------------------------------
    story.append(Paragraph("6. Soporte y Contacto", h1_style))
    support_p = Paragraph(
        "Para cualquier consulta relacionada con la planificación de un pedido, cambio de dirección o incidencia en destino, "
        "pueden contactar directamente con el departamento de logística de <b>PERSYCOM</b> a través de los canales habituales.<br/>"
        "<i>Plataforma PERSY RUTAS — persyrutas.persycom.com</i>",
        body_style,
    )
    story.append(support_p)

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"Guía generada con éxito en: {output_path}")


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "GUIA_USUARIO_PORTAL_UNIVERS.pdf"
    generate_guide_pdf(out)
