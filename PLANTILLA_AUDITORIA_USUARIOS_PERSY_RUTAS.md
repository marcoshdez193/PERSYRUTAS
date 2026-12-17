# Plantilla de auditoria de usuarios

## Objetivo

Esta auditoria sirve para revisar la app local actual de `PERSY RUTAS` antes de empezar la version PHP.

Buscamos detectar:
- fallos reales
- mejoras utiles
- pantallas confusas
- pasos que faltan
- comportamientos que deberian cambiar

Importante:
- la referencia funcional es la app local actual
- si algo ya funciona bien, tambien conviene indicarlo
- si una mejora es solo una idea, marcarla como mejora, no como fallo

## Como rellenarla

Para cada bloque:
1. probar las acciones indicadas
2. marcar si todo esta bien o no
3. anotar fallos concretos
4. anotar mejoras deseadas

Si detectas un fallo, intenta indicar:
- donde ocurre
- que has hecho
- que ha pasado
- que esperabas que pasara

## Datos de la auditoria

- Usuario:
- Fecha:
- Area o puesto:

## Escala recomendada

Usa esta clasificacion:
- `OK`: funciona bien
- `MEJORA`: no esta mal, pero se puede mejorar
- `FALLO`: algo funciona mal o de forma incompleta
- `NO USO`: ese bloque no lo utilizo en mi trabajo

## 1. Pendientes / Importacion PDF

### Revisar
- ver pedidos pendientes
- asignar fecha a un pedido
- asignar fecha a varios pedidos
- importar PDFs
- revisar que pasa cuando un PDF ya existe
- revisar que pasa cuando un PDF falla
- revisar warnings tras importacion
- revisar la pastilla `FECHAR`

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 2. Pedido manual

### Revisar
- crear pedido manual
- rellenar cliente, direccion, CP/Ciudad, importe, portes
- marcar `AGENCIA`
- poner fecha de ruta
- usar el campo `PDO.` con textos de WhatsApp
- comprobar que despues de crear entra en `Editar pedido`

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 3. Editar pedido

### Revisar
- editar datos del pedido
- cambiar fecha de ruta
- cambiar cliente/direccion
- usar direccion habitual del cliente
- marcar entregado / quitar entregado
- renombrar pedido
- borrar pedido

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 4. Bultos

### Revisar
- anadir bulto
- editar bulto
- borrar bulto
- anadir varios bultos seguidos
- revisar largos especiales `450+ cm`
- revisar si las cantidades y medidas quedan claras

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 5. Clientes

### Revisar
- buscar cliente
- editar cliente
- revisar info del cliente
- revisar historico de pedidos
- comprobar direccion habitual
- comprobar importacion de clientes si aplica

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 6. Planificador mensual

### Revisar
- ver rutas del mes
- comprobar nombres de ruta
- comprobar colores: rojo, azul contratado y verde entregado
- comprobar warnings por ruta
- comprobar alerta `450+ cm`
- comprobar festivos
- exportar `Excel mes`

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 7. Ruta del dia

### Revisar
- guardar orden de ruta
- mover pedidos
- mover ruta completa a otro dia
- crear nueva ruta del mismo dia
- borrar ruta vacia
- editar nombre de ruta
- marcar / desmarcar `CONTRATADO`
- revisar `ALB`
- revisar horas, kms, dia y hora

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 8. Hojas operativas

### Revisar
- `Carga`
- `Taller`
- `Seguimiento`
- `Contabilidad`

### Comprobar
- columnas correctas
- orden correcto
- nombre de ruta visible
- telefonos
- datos legibles para trabajo diario

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 9. Estadisticas

### Revisar
- resumen mensual
- grafico mensual
- clientes del periodo
- filtros ano / mes
- selector `Pedidos / Bultos / Importe HT`
- `Todos / Top 10`

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 10. PERSYVEX

### Revisar
- actualizar desde Excel
- guardar cambios
- cambiar `Prevision`
- cambiar `Estado`
- usar `Enrutar`
- borrar seleccionados
- filtrar por estado

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 11. Procesados / Univers

### Revisar
- ver historial reciente
- comprobar `Ejecutar ahora`
- comprobar mensajes de importacion
- comprobar mensajes de error si aplica

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## 12. Operativa general

### Revisar
- velocidad general
- claridad de textos
- facilidad de uso
- errores o mensajes confusos
- pasos repetitivos que podrian simplificarse

### Estado
- Estado general:

### Fallos detectados
- 

### Mejoras propuestas
- 

### Comentarios
- 

## Resumen final del usuario

### 1. Los 3 fallos mas importantes
- 
- 
- 

### 2. Las 3 mejoras que mas aportarian
- 
- 
- 

### 3. Valoracion general
- Muy buena
- Buena
- Mejorable
- Floja

### 4. Comentario final
- 

## Consolidacion interna

Cuando recojais varias auditorias, conviene agrupar cada punto asi:
- `CRITICO`
- `ALTO`
- `MEDIO`
- `BAJO`

Y separar:
- `fallos a corregir antes de PHP`
- `mejoras para valorar`
- `ideas para una fase posterior`
