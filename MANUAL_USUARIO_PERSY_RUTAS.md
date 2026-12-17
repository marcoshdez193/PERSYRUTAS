# Manual de usuario de PERSY RUTAS

## 1. Objetivo
`PERSY RUTAS` sirve para:
- importar pedidos desde PDF
- revisar pedidos pendientes
- planificar rutas
- editar pedidos, bultos y clientes
- generar hojas operativas
- seguir pedidos `PERSYVEX`
- automatizar la descarga e importacion de pedidos de Univers

## 2. Flujo operativo

### 2.1 Univers y procesados
La pestaña `Procesados` registra la automatizacion de Univers.

Comportamiento actual:
- revisa la web de Univers cada 30 minutos
- horario: `06:30` a `16:00`
- descarga el PDF frances de los pedidos del dia
- lo deja en `pdf_inbox`
- ejecuta la importacion y registra el resultado

En `Procesados` puedes:
- ver si hubo importaciones
- ver si no habia pedidos nuevos
- ver errores de login, descarga o importacion
- lanzar un ciclo manual con `Ejecutar ahora`

### 2.2 Pendientes
Aqui aparecen los pedidos sin `Fecha de ruta`.

Pastillas importantes:
- `Pendiente`: aun no esta planificado
- `FECHAR`: ya no aparece en Univers y deberia pasar a una ruta

Acciones habituales:
- asignar fecha a un pedido
- asignar fecha a varios pedidos a la vez
- moverlos a una ruta del dia

### 2.3 Planificador
Muestra el calendario mensual de rutas.

Colores de nombre de ruta:
- rojo: ruta pendiente
- azul: ruta `CONTRATADO`
- verde: ruta entregada

Tambien puede mostrar:
- `450+ cm`
- avisos de festivo
- nombre de la ruta

`Excel mes` incluye:
- pedidos de las rutas del mes
- al final, un bloque separado con pedidos `AGENCIA`

### 2.4 Ruta del dia
Desde aqui puedes:
- ordenar pedidos
- mover pedidos
- mover una ruta completa a otro dia
- crear varias rutas el mismo dia
- marcar `CONTRATADO`
- marcar `ALB`
- rellenar `KMS`, `TIEMPO`, `Dia`, `Hora`

Hojas disponibles:
- `Carga`
- `Seguimiento`
- `Contabilidad`

### 2.5 Pedido manual
Sirve para crear pedidos sin PDF.

Funciones importantes:
- campo `PDO.` con icono de WhatsApp
- interpreta textos como:
  - `BRISOFLEX PX260742 2B`
  - `PX260742 BRISOFLEX 2 Bultos`
- rellena automaticamente:
  - numero de pedido
  - cliente
  - bultos
- si el cliente existe, trae sus datos
- si no existe, deja `METER EN MANUAL` en los campos a revisar

### 2.6 Clientes
Permite:
- buscar clientes
- editar su ficha
- mantener telefono, direccion e info
- revisar historico de pedidos con `Pdos`

### 2.7 PERSYVEX
La pestaña `PERSYVEX` trabaja con un Excel externo.

Campos principales:
- `Pedido`
- `Cliente`
- `Referencia`
- `Fecha`
- `Prevision`
- `Estado`
- `Notas`

Funciones:
- actualizar desde Excel
- guardar cambios
- borrar seleccionados
- filtrar por estado
- enrutar un pedido hacia `Pedido manual`

## 3. Carpetas operativas
- Entrada PDFs: `T:\pdf_inbox`
- Procesados: `T:\pdf_processed`
- Error: `T:\pdf_error`
- Base de datos: `T:\data\transporte.db`

## 4. Problemas frecuentes

### No aparece un pedido nuevo
- revisar `Procesados`
- revisar `T:\pdf_error`
- buscarlo desde `Pedidos`

### Un pedido sigue en pendientes pero ya no deberia
- si tiene `FECHAR`, ya toca darle fecha de ruta

### Un pedido manual no se completa solo
- revisar el texto pegado en `PDO.`
- comprobar que el pedido empiece por `PX`
- comprobar que la cantidad de bultos vaya en numero

### No se ve una ruta en planificador
- falta `Fecha de ruta`

## 5. Mantenimiento
- Backups y restauracion: [BACKUP_RESTAURACION.md](T:\BACKUP_RESTAURACION.md)
- Variables de entorno para servidor: [ENV_SERVIDOR_EJEMPLO.txt](T:\ENV_SERVIDOR_EJEMPLO.txt)
