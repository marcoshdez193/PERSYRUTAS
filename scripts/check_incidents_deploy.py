import sqlite3


database = sqlite3.connect('/srv/persyrutas/data/transporte.db')
print('pedidos=', database.execute('SELECT COUNT(*) FROM orders').fetchone()[0])
print('usuarios=', database.execute('SELECT COUNT(*) FROM app_users').fetchone()[0])
print(
    'tabla_incidencias=',
    database.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='incidents'").fetchone()[0],
)
print(
    'tabla_marcados_univers=',
    database.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='univers_order_marks'").fetchone()[0],
)
print(
    'univers_con_datos_sensibles=',
    database.execute("SELECT COUNT(*) FROM app_users WHERE role='univers' AND sensitive_data<>0").fetchone()[0],
)
