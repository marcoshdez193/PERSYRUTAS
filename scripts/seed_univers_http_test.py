from sqlalchemy.orm import Session

from app import main


with Session(main.engine) as session:
    if not session.query(main.Client).first():
        session.add(main.Client(name='Cliente de prueba'))
        session.commit()
