from pathlib import Path
import sys

from jinja2 import Environment
from sqlalchemy.orm import Session

sys.path.insert(0, '/srv/persyrutas')

from app import main


for template in Path('app/templates').glob('*.html'):
    Environment().parse(template.read_text(encoding='utf-8'))

with Session(main.engine) as session:
    session.add(main.Order(order_no='TEST-INC', client_name='Cliente', source='manual'))
    session.commit()

response = main.incident_routes_module.create_incident(
    order_no='TEST-INC',
    client='Cliente',
    concept='Prueba',
    body='Observacion',
)

with Session(main.engine) as session:
    order = session.get(main.Order, 'TEST-INC')
    assert response.status_code == 303
    assert len(order.incidents) == 1
    assert order.incidents[0].concept == 'Prueba'

print('INCIDENCIAS_OK')
