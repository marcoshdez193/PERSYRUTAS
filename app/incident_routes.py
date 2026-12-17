from datetime import datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse


router = APIRouter()

_templates = _engine = _Incident = _Order = _Session = _select = _norm = _redirect_notice = None


def configure(**deps):
    globals().update({f'_{name}': value for name, value in deps.items()})


@router.get('/incidents', response_class=HTMLResponse)
def incidents_page(request: Request, order_no: str = ''):
    with _Session(_engine) as session:
        selected_order_no = _norm(order_no)
        statement = _select(_Incident)
        if selected_order_no:
            statement = statement.where(_Incident.order_no == selected_order_no)
        incidents = session.execute(statement.order_by(_Incident.created_at.desc(), _Incident.id.desc())).scalars().all()
        selected_order = session.get(_Order, selected_order_no) if selected_order_no else None

    return _templates.TemplateResponse(
        request,
        'incidents.html',
        {
            'request': request,
            'incidents': incidents,
            'selected_order': selected_order,
            'now': datetime.now().strftime('%d/%m/%Y %H:%M'),
        },
    )


@router.post('/incidents')
def create_incident(
    order_no: str = Form(''),
    client: str = Form(''),
    concept: str = Form(''),
    body: str = Form(''),
):
    order_no = _norm(order_no)
    client = _norm(client)
    concept = _norm(concept)
    body = _norm(body)

    if not client or not concept or not body:
        return _redirect_notice('/incidents', 'Completa cliente, concepto y cuerpo', 'error')

    with _Session(_engine) as session:
        order = session.get(_Order, order_no) if order_no else None
        if order_no and not order:
            return _redirect_notice('/incidents', f'No existe el pedido {order_no}', 'error')
        session.add(_Incident(order_no=order_no or None, client=client, concept=concept, body=body))
        session.commit()

    return _redirect_notice('/incidents', 'Incidencia registrada')


@router.post('/incidents/{incident_id}/edit')
def edit_incident(
    incident_id: int,
    order_no: str = Form(''),
    client: str = Form(''),
    concept: str = Form(''),
    body: str = Form(''),
):
    order_no, client, concept, body = _norm(order_no), _norm(client), _norm(concept), _norm(body)
    return_to = f'/incidents?order_no={order_no}' if order_no else '/incidents'
    if not client or not concept or not body:
        return _redirect_notice(return_to, 'Completa cliente, concepto y cuerpo', 'error')
    with _Session(_engine) as session:
        incident = session.get(_Incident, incident_id)
        if not incident:
            return _redirect_notice('/incidents', 'La incidencia ya no existe', 'error')
        if order_no and not session.get(_Order, order_no):
            return _redirect_notice('/incidents', f'No existe el pedido {order_no}', 'error')
        incident.order_no = order_no or None
        incident.client = client
        incident.concept = concept
        incident.body = body
        session.commit()
    return _redirect_notice(return_to, 'Incidencia actualizada')


@router.post('/incidents/{incident_id}/delete')
def delete_incident(incident_id: int):
    with _Session(_engine) as session:
        incident = session.get(_Incident, incident_id)
        if not incident:
            return _redirect_notice('/incidents', 'La incidencia ya no existe', 'error')
        order_no = incident.order_no
        session.delete(incident)
        session.commit()
    return_to = f'/incidents?order_no={order_no}' if order_no else '/incidents'
    return _redirect_notice(return_to, 'Incidencia eliminada')
