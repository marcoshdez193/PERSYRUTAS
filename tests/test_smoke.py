import asyncio
import gc
import tempfile
from datetime import datetime
from io import BytesIO
import unittest
import warnings
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import app.main as m
import app.order_routes as order_routes
import app.attachment_routes as attachment_routes
import app.pdf_helpers as pdfh
from starlette.datastructures import FormData
from starlette.requests import Request
from openpyxl import Workbook, load_workbook
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import Session, close_all_sessions


class _FakeRequest:
    def __init__(self, items):
        self._form = FormData(items)

    async def form(self):
        return self._form


class _FakeUpload:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self, size: int = -1):
        return self._data if size < 0 else self._data[:size]

    async def close(self):
        return None


warnings.filterwarnings("ignore", category=SAWarning)
warnings.filterwarnings("ignore", category=ResourceWarning)


class TransporteSmokeTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._tmp_path = Path(self._tmpdir.name)
        self._db_path = self._tmp_path / "test.db"
        self._old_engine = m.engine
        self._old_pdf_inbox = m.PDF_INBOX
        self._old_pdf_processed = m.PDF_PROCESSED
        self._old_pdf_error = m.PDF_ERROR
        self._old_order_attachments = m.ORDER_ATTACHMENTS
        self._engine = m.create_engine(f"sqlite:///{self._db_path}", echo=False, future=True)
        m.engine = self._engine
        m.PDF_INBOX = self._tmp_path / 'pdf_inbox'
        m.PDF_PROCESSED = self._tmp_path / 'pdf_processed'
        m.PDF_ERROR = self._tmp_path / 'pdf_error'
        m.ORDER_ATTACHMENTS = self._tmp_path / 'order_attachments'
        m.PDF_INBOX.mkdir(exist_ok=True)
        m.PDF_PROCESSED.mkdir(exist_ok=True)
        m.PDF_ERROR.mkdir(exist_ok=True)
        m.ORDER_ATTACHMENTS.mkdir(exist_ok=True)
        m._configure_routers()
        m.Base.metadata.create_all(self._engine)

    def tearDown(self):
        close_all_sessions()
        m.engine = self._old_engine
        m.PDF_INBOX = self._old_pdf_inbox
        m.PDF_PROCESSED = self._old_pdf_processed
        m.PDF_ERROR = self._old_pdf_error
        m.ORDER_ATTACHMENTS = self._old_order_attachments
        m._configure_routers()
        self._engine.dispose(close=True)
        gc.collect()
        self._tmpdir.cleanup()

    def test_order_attachments_upload_list_and_delete(self):
        with Session(m.engine) as s:
            s.add(m.Order(order_no='ADJ-100', source='pdf'))
            s.commit()

        response = asyncio.run(attachment_routes.upload_attachments(
            'ADJ-100',
            [_FakeUpload('entrega.jpg', b'\xff\xd8\xfffoto')],
            '/orders',
        ))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(attachment_routes.list_order_attachments('ADJ-100'), [{'name': 'entrega.jpg', 'kind': 'image'}])

        response = attachment_routes.delete_attachment('ADJ-100', 'entrega.jpg', '/orders')
        self.assertEqual(response.status_code, 303)
        self.assertEqual(attachment_routes.list_order_attachments('ADJ-100'), [])

    def test_create_manual_order_accepts_andorra_postal_city(self):
        response = m.create_order(
            order_no='AND-100',
            reference='REF-AND',
            client_code='AD1',
            client_name='CLIENTE ANDORRA',
            phone='+376123456',
            info_text='',
            address_line='Avinguda Meritxell 1',
            postal_city='AD-500 - ANDORRA LA VELLA',
            amount_ht='',
            transport_fee='',
            ship_date='',
            next='',
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn('notice=Pedido+AND-100+creado+correctamente', response.headers['location'])

        with Session(m.engine) as s:
            order = s.get(m.Order, 'AND-100')
            self.assertIsNotNone(order)
            self.assertEqual(order.postal_city, 'AD-500 - ANDORRA LA VELLA')

    def test_create_manual_order_persists_and_redirects_with_notice(self):
        response = m.create_order(
            order_no="MAN-100",
            reference="REF-1",
            client_code="064",
            client_name="ODYSEE, SAS",
            phone="+33123456789",
            info_text="Llamar antes",
            address_line="14 rue du Loing",
            postal_city="77140 - SAINT-PIERRE-LES-NEMOURS",
            amount_ht="60,03 ?",
            transport_fee="0,00 ?",
            ship_date="2026-03-18",
            next="",
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("notice=Pedido+MAN-100+creado+correctamente", response.headers["location"])

        with Session(m.engine) as s:
            order = s.get(m.Order, "MAN-100")
            self.assertIsNotNone(order)
            self.assertEqual(order.info_text, "Llamar antes")
            self.assertEqual(order.ship_date.date().isoformat(), "2026-03-18")

    def test_create_manual_order_redirects_to_edit_even_with_queue_next(self):
        response = m.create_order(
            order_no="MAN-NEXT",
            reference="REF-Q",
            client_code="123",
            client_name="Cliente test",
            phone="600000000",
            info_text="",
            address_line="Calle 1",
            postal_city="28001 - MADRID",
            amount_ht="",
            transport_fee="",
            ship_date="",
            next="/queue",
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn('/order/MAN-NEXT/edit', response.headers['location'])
        self.assertNotIn('/queue', response.headers['location'])

    def test_create_manual_order_creates_package_from_package_qty(self):
        response = m.create_order(
            order_no="WA-100",
            reference="",
            client_code="",
            client_name="Cliente WhatsApp",
            phone="600000000",
            info_text="",
            address_line="Calle 1",
            postal_city="28001 - MADRID",
            amount_ht="",
            transport_fee="",
            ship_date="",
            is_agency="",
            package_qty="2",
            next="",
            target_route_id="",
            persyvex_row_id="",
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            packages = s.execute(m.select(m.Package).where(m.Package.order_no == "WA-100")).scalars().all()
            self.assertEqual(len(packages), 1)
            self.assertEqual(packages[0].qty, 2)

    def test_parse_whatsapp_manual_order_prefills_known_client(self):
        with Session(m.engine) as s:
            s.add(
                m.Client(
                    name="BRISOFLEX",
                    client_no="BRI-01",
                    phone="+33111222333",
                    address_line="Rue Test 1",
                    postal_city="75001 - PARIS",
                    info_text="Cliente habitual",
                )
            )
            s.commit()

        response = asyncio.run(
            order_routes.parse_whatsapp_manual_order(
                _FakeRequest(
                    [
                        ("whatsapp_text", "PX260742 BRISOFLEX 2 Bultos"),
                        ("next", "/queue"),
                    ]
                )
            )
        )

        self.assertEqual(response.status_code, 303)
        target = response.headers["location"]
        self.assertIn("/order/new?", target)
        query = parse_qs(urlparse(target).query)
        self.assertEqual(query["order_no"][0], "PX260742")
        self.assertEqual(query["client_name"][0], "BRISOFLEX")
        self.assertEqual(query["package_qty"][0], "2")
        self.assertEqual(query["client_code"][0], "BRI-01")
        self.assertEqual(query["phone"][0], "+33111222333")
        self.assertEqual(query["address_line"][0], "Rue Test 1")
        self.assertEqual(query["postal_city"][0], "75001 - PARIS")

    def test_parse_whatsapp_manual_order_sets_manual_placeholders_when_client_missing(self):
        response = asyncio.run(
            order_routes.parse_whatsapp_manual_order(
                _FakeRequest(
                    [
                        ("whatsapp_text", "BRISOFLEX PX260742 2B"),
                        ("next", "/queue"),
                    ]
                )
            )
        )

        self.assertEqual(response.status_code, 303)
        query = parse_qs(urlparse(response.headers["location"]).query)
        self.assertEqual(query["order_no"][0], "PX260742")
        self.assertEqual(query["client_name"][0], "BRISOFLEX")
        self.assertEqual(query["package_qty"][0], "2")
        self.assertEqual(query["phone"][0], "METER EN MANUAL")
        self.assertEqual(query["address_line"][0], "METER EN MANUAL")
        self.assertEqual(query["postal_city"][0], "METER EN MANUAL")

    def test_edit_order_allows_renaming_order_number(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no="OLD-1",
                    source="manual",
                    client_name="Cliente test",
                    address_line="Calle 1",
                    postal_city="28001 - MADRID",
                )
            )
            s.commit()

        response = m.save_order(
            order_no="OLD-1",
            order_no_new="NEW-1",
            reference="REF-NEW",
            client_code="123",
            client_name="Cliente test",
            phone="600000000",
            info_text="Recogida",
            address_line="Calle 1",
            postal_city="28001 - MADRID",
            amount_ht="",
            transport_fee="",
            ship_date="2026-03-19",
            delivered="",
            delivery_date="",
            next="/order/OLD-1/edit",
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("/order/NEW-1/edit", response.headers["location"])
        self.assertIn("notice=Pedido+NEW-1+guardado+correctamente", response.headers["location"])

        with Session(m.engine) as s:
            self.assertIsNone(s.get(m.Order, "OLD-1"))
            order = s.get(m.Order, "NEW-1")
            self.assertIsNotNone(order)
            self.assertEqual(order.reference, "REF-NEW")
            self.assertEqual(order.info_text, "Recogida")


    def test_manual_attachment_upload_and_rename_follow_order(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no="ATT-1",
                    source="manual",
                    client_name="Cliente adjunto",
                    address_line="Calle 1",
                    postal_city="28001 - MADRID",
                )
            )
            s.commit()

        response_upload = asyncio.run(
            m.upload_order_attachment(
                order_no="ATT-1",
                attachment=_FakeUpload("albaran.jpg", b"fake-jpg-data"),
                next="/order/ATT-1/edit",
            )
        )

        self.assertEqual(response_upload.status_code, 303)
        self.assertIn("Archivo+adjuntado+correctamente", response_upload.headers["location"])
        self.assertTrue((m.PDF_PROCESSED / "manual-order-ATT-1.jpg").exists())

        response_rename = m.save_order(
            order_no="ATT-1",
            order_no_new="ATT-2",
            reference="",
            client_code="",
            client_name="Cliente adjunto",
            phone="",
            info_text="",
            address_line="Calle 1",
            postal_city="28001 - MADRID",
            amount_ht="",
            transport_fee="",
            ship_date="",
            delivered="",
            delivery_date="",
            next="/order/ATT-1/edit",
        )

        self.assertEqual(response_rename.status_code, 303)
        self.assertFalse((m.PDF_PROCESSED / "manual-order-ATT-1.jpg").exists())
        self.assertTrue((m.PDF_PROCESSED / "manual-order-ATT-2.jpg").exists())


    def test_delete_order_removes_packages_and_route_stop(self):
        with Session(m.engine) as s:
            order = m.Order(
                order_no="DEL-1",
                source="manual",
                client_name="Cliente",
                address_line="Calle 2",
                postal_city="28002 - MADRID",
            )
            s.add(order)
            s.add(m.Package(order_no="DEL-1", qty=2, package_type="Normal"))
            s.add(m.RouteStop(day="2026-03-18", order_no="DEL-1", position=1))
            s.commit()

        response = m.delete_order(order_no="DEL-1", next="/queue")

        self.assertEqual(response.status_code, 303)
        self.assertIn("notice=pedido", response.headers["location"])

        with Session(m.engine) as s:
            self.assertIsNone(s.get(m.Order, "DEL-1"))
            packages = s.execute(m.select(m.Package).where(m.Package.order_no == "DEL-1")).scalars().all()
            stops = s.execute(m.select(m.RouteStop).where(m.RouteStop.order_no == "DEL-1")).scalars().all()
            self.assertEqual(packages, [])
            self.assertEqual(stops, [])

    def test_queue_assign_date_bulk_updates_all_selected_orders(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no="Q-1", source="manual", client_name="A", address_line="Dir 1", postal_city="28001 - MADRID"),
                    m.Order(order_no="Q-2", source="manual", client_name="B", address_line="Dir 2", postal_city="28002 - MADRID"),
                ]
            )
            s.commit()

        request = _FakeRequest([
            ("order_no", "Q-1"),
            ("order_no", "Q-2"),
            ("ship_date", "2026-03-20"),
        ])
        response = asyncio.run(m.queue_assign_date_bulk(request))

        self.assertEqual(response.status_code, 303)
        self.assertIn("2+pedidos+asignados", response.headers["location"])

        with Session(m.engine) as s:
            q1 = s.get(m.Order, "Q-1")
            q2 = s.get(m.Order, "Q-2")
            self.assertEqual(q1.ship_date.date().isoformat(), "2026-03-20")
            self.assertEqual(q2.ship_date.date().isoformat(), "2026-03-20")

    def test_route_deliver_bulk_marks_selected_orders_delivered(self):
        ship_dt = m.datetime(2026, 3, 21)
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no="R-1", source="manual", client_name="A", address_line="Dir 1", postal_city="28001 - MADRID", ship_date=ship_dt),
                    m.Order(order_no="R-2", source="manual", client_name="B", address_line="Dir 2", postal_city="28002 - MADRID", ship_date=ship_dt),
                ]
            )
            s.commit()

        request = _FakeRequest([
            ("order_no", "R-1"),
            ("order_no", "R-2"),
            ("delivery_date", "2026-03-22"),
        ])
        response = asyncio.run(m.route_deliver_bulk(request, "2026-03-21"))

        self.assertEqual(response.status_code, 303)
        self.assertIn("2+pedidos+marcados+como+entregados", response.headers["location"])

        with Session(m.engine) as s:
            r1 = s.get(m.Order, "R-1")
            r2 = s.get(m.Order, "R-2")
            self.assertEqual(r1.delivery_date.date().isoformat(), "2026-03-22")
            self.assertEqual(r2.delivery_date.date().isoformat(), "2026-03-22")

    def test_planner_toggle_holiday_marks_and_unmarks_day(self):
        response_mark = m.planner_toggle_holiday(holiday_date="2026-03-19", month="2026-03")

        self.assertEqual(response_mark.status_code, 303)
        self.assertIn("Festivo+marcado+en+2026-03-19", response_mark.headers["location"])

        with Session(m.engine) as s:
            self.assertIsNotNone(s.get(m.Holiday, "2026-03-19"))

        response_unmark = m.planner_toggle_holiday(holiday_date="2026-03-19", month="2026-03")

        self.assertEqual(response_unmark.status_code, 303)
        self.assertIn("Festivo+quitado+en+2026-03-19", response_unmark.headers["location"])

        with Session(m.engine) as s:
            self.assertIsNone(s.get(m.Holiday, "2026-03-19"))


    def test_clients_create_and_edit_persist_info_text(self):
        response_create = m.clients_new(
            name="Cliente notas",
            client_no="900",
            phone="600111222",
            address_line="Rue Exemple 1",
            postal_city="75001 - PARIS",
            info_text="entregar por la manana",
        )

        self.assertEqual(response_create.status_code, 303)
        self.assertIn("Cliente+Cliente+notas+creado+correctamente", response_create.headers["location"])

        with Session(m.engine) as s:
            client = s.execute(m.select(m.Client).where(m.Client.name == "Cliente notas")).scalar_one()
            client_id = client.id
            self.assertEqual(client.info_text, "entregar por la manana")

        response_edit = m.clients_edit(
            client_id=client_id,
            name="Cliente notas",
            client_no="900",
            phone="600111222",
            address_line="Rue Exemple 1",
            postal_city="75001 - PARIS",
            info_text="cliente de contado",
        )

        self.assertEqual(response_edit.status_code, 303)
        self.assertIn("Cliente+Cliente+notas+actualizado+correctamente", response_edit.headers["location"])

        with Session(m.engine) as s:
            client = s.get(m.Client, client_id)
            self.assertEqual(client.info_text, "cliente de contado")

    def test_package_add_update_and_delete_cycle(self):
        with Session(m.engine) as s:
            s.add(m.Order(order_no="PKG-1", source="manual", client_name="Cliente", address_line="Dir 1", postal_city="28001 - MADRID"))
            s.commit()

        response_add = m.add_package(
            order_no="PKG-1",
            qty="0",
            length_cm="120",
            width_cm="25",
            height_cm="19",
            pallet="suelo",
            package_type="Normal",
            package_info="recogida",
            next="/order/PKG-1/edit",
        )

        self.assertEqual(response_add.status_code, 303)
        self.assertIn("Bulto", response_add.headers["location"])

        with Session(m.engine) as s:
            pkg = s.execute(m.select(m.Package).where(m.Package.order_no == "PKG-1")).scalar_one()
            pkg_id = pkg.id
            self.assertEqual(pkg.qty, 0)
            self.assertEqual(pkg.package_info, "recogida")

        response_update = m.update_package(
            pkg_id=pkg_id,
            order_no="PKG-1",
            qty="2",
            length_cm="140",
            width_cm="30",
            height_cm="20",
            pallet="1",
            package_type="Cierre",
            package_info="2 en 1",
            next="/order/PKG-1/edit",
        )

        self.assertEqual(response_update.status_code, 303)
        self.assertIn("Bulto+actualizado+correctamente", response_update.headers["location"])

        with Session(m.engine) as s:
            pkg = s.get(m.Package, pkg_id)
            self.assertEqual(pkg.qty, 2)
            self.assertEqual(pkg.length_cm, 140)
            self.assertEqual(pkg.package_type, "Cierre")
            self.assertEqual(pkg.package_info, "2 en 1")

        response_delete = m.delete_package(pkg_id=pkg_id, order_no="PKG-1", next="/order/PKG-1/edit")

        self.assertEqual(response_delete.status_code, 303)
        self.assertIn("Bulto+borrado+correctamente", response_delete.headers["location"])

        with Session(m.engine) as s:
            self.assertIsNone(s.get(m.Package, pkg_id))

    def test_edit_order_package_forms_stay_on_order_page(self):
        with Session(m.engine) as s:
            s.add(m.Order(order_no="PKG-NEXT", source="manual", client_name="Cliente", address_line="Dir 1", postal_city="28001 - MADRID"))
            s.add(m.Package(order_no="PKG-NEXT", qty=1, length_cm=100, width_cm=20, height_cm=10, package_type="Normal"))
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/order/PKG-NEXT/edit", "query_string": b"next=%2Fqueue", "headers": []})
        response = m.edit_order(request, "PKG-NEXT", next="/queue")

        self.assertEqual(response.status_code, 200)
        body = response.body.decode('utf-8')
        self.assertGreaterEqual(body.count('name="next" value="/order/PKG-NEXT/edit"'), 4)

    def test_planner_toggle_holiday_rejects_invalid_date(self):
        response = m.planner_toggle_holiday(holiday_date="2026-02-31", month="2026-02")

        self.assertEqual(response.status_code, 303)
        self.assertIn("notice_type=error", response.headers["location"])
        self.assertIn("Selecciona+una+fecha+valida", response.headers["location"])


    def test_planner_create_route_creates_empty_route_on_selected_day(self):
        response = m.planner_create_route(create_route_date="2026-03-20", month="2026-03")

        self.assertEqual(response.status_code, 303)
        self.assertIn("Ruta+creada+en+2026-03-20", response.headers["location"])

        with Session(m.engine) as s:
            routes = s.execute(m.select(m.Route).where(m.Route.day == "2026-03-20").order_by(m.Route.sort_index.asc(), m.Route.id.asc())).scalars().all()
            self.assertEqual(len(routes), 1)
            self.assertEqual(routes[0].day, "2026-03-20")

    def test_planner_create_route_rejects_invalid_date(self):
        response = m.planner_create_route(create_route_date="2026-02-31", month="2026-02")

        self.assertEqual(response.status_code, 303)
        self.assertIn("notice_type=error", response.headers["location"])
        self.assertIn("Selecciona+una+fecha+valida", response.headers["location"])
    def test_planner_page_returns_expected_context(self):
        ship_dt = m.datetime(2026, 3, 19)
        with Session(m.engine) as s:
            s.add(m.Holiday(day="2026-03-19"))
            s.add(m.RouteDayMeta(day='2026-03-19', route_name='Francia'))
            s.add_all(
                [
                    m.Order(order_no="PL-1", source="manual", client_name="A", address_line="Dir 1", postal_city="28001 - MADRID", ship_date=ship_dt, delivery_date=ship_dt, reference="", phone="600000001", geo_lon=1.0, geo_lat=1.0),
                    m.Order(order_no="PL-2", source="manual", client_name="B", address_line="Dir 2", postal_city="28002 - MADRID", ship_date=ship_dt, delivery_date=ship_dt, reference="REF-PL", phone="600000002", geo_lon=2.0, geo_lat=2.0),
                    m.Package(order_no="PL-1", qty=2, length_cm=100, width_cm=20, height_cm=10, package_type="Normal"),
                    m.Package(order_no="PL-2", qty=1, length_cm=460, width_cm=30, height_cm=15, package_type="Normal"),
                ]
            )
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/planner", "query_string": b"month=2026-03", "headers": []})
        response = m.planner(request, month="2026-03", holiday_date="2026-03-19")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["month"], "2026-03")
        self.assertEqual(response.context["summary"]["total_days_with_orders"], 1)
        self.assertEqual(response.context["summary"]["total_orders"], 2)
        self.assertEqual(response.context["summary"]["total_packages"], 3)
        self.assertEqual(response.context["summary"]["total_warnings"], 1)
        self.assertTrue(response.context["selected_holiday_is_marked"])
        self.assertIn("2026-03-19", response.context["holiday_days"])

        day_cell = next(cell for cell in response.context["calendar_cells"] if cell.get("date") == "2026-03-19")
        self.assertTrue(day_cell["is_holiday"])
        self.assertTrue(day_cell["has_route"])
        self.assertEqual(day_cell["route_name"], 'Francia')
        self.assertTrue(day_cell["all_delivered"])
        self.assertEqual(day_cell["orders"], 2)
        self.assertEqual(day_cell["packages"], 3)
        self.assertEqual(day_cell["warnings"], 1)
        self.assertTrue(day_cell["has_long_packages"])

    def test_planner_marks_contracted_route_until_all_delivered(self):
        ship_dt = m.datetime(2026, 3, 21)
        delivered_dt = m.datetime(2026, 3, 22)
        with Session(m.engine) as s:
            route_blue = m.Route(day='2026-03-21', sort_index=1, name='PORTUGAL', is_contracted=True)
            route_green = m.Route(day='2026-03-22', sort_index=1, name='FRANCIA', is_contracted=True)
            s.add_all([route_blue, route_green])
            s.flush()
            s.add_all(
                [
                    m.Order(order_no='CTR-1', source='manual', client_name='A', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=ship_dt, route_id=route_blue.id),
                    m.Order(order_no='CTR-2', source='manual', client_name='B', address_line='Dir 2', postal_city='28002 - MADRID', ship_date=delivered_dt, delivery_date=delivered_dt, route_id=route_green.id),
                ]
            )
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/planner", "query_string": b"month=2026-03", "headers": []})
        response = m.planner(request, month="2026-03")

        blue_day = next(cell for cell in response.context["calendar_cells"] if cell.get("date") == "2026-03-21")
        green_day = next(cell for cell in response.context["calendar_cells"] if cell.get("date") == "2026-03-22")

        self.assertTrue(blue_day["routes"][0]["is_contracted"])
        self.assertFalse(blue_day["routes"][0]["all_delivered"])
        self.assertTrue(green_day["routes"][0]["is_contracted"])
        self.assertTrue(green_day["routes"][0]["all_delivered"])

    def test_planner_export_returns_monthly_excel_grouped_by_route(self):
        ship_dt = m.datetime(2026, 3, 18)
        with Session(m.engine) as s:
            route_a = m.Route(day='2026-03-18', sort_index=1, name='PORTUGAL', route_cost=5)
            route_b = m.Route(day='2026-03-18', sort_index=2, name='FRANCIA', route_cost=8)
            s.add_all([route_a, route_b])
            s.flush()
            s.add_all(
                [
                    m.Order(order_no='XLS-1', source='manual', client_code='111', client_name='Cliente A', address_line='Dir A', postal_city='28001 - MADRID', ship_date=ship_dt, delivery_date=m.datetime(2026, 3, 19), amount_ht='10,00 €', transport_fee='1,00 €', route_id=route_a.id),
                    m.Order(order_no='XLS-2', source='manual', client_code='222', client_name='Cliente B', address_line='Dir B', postal_city='28002 - MADRID', ship_date=ship_dt, amount_ht='20,00 €', transport_fee='2,00 €', route_id=route_b.id),
                    m.Order(order_no='XLS-AG', source='manual', client_code='999', client_name='Cliente Agencia', address_line='Dir Agencia', postal_city='08001 - BARCELONA', ship_date=m.datetime(2026, 3, 24), delivery_date=m.datetime(2026, 3, 25), amount_ht='30,00 €', transport_fee='3,00 €', is_agency=True),
                    m.Package(order_no='XLS-1', qty=1, length_cm=100, width_cm=20, height_cm=10, package_type='Normal'),
                    m.Package(order_no='XLS-1', qty=2, length_cm=80, width_cm=25, height_cm=12, package_type='Normal'),
                    m.Package(order_no='XLS-2', qty=1, length_cm=None, width_cm=30, height_cm=15, package_type=None),
                    m.Package(order_no='XLS-AG', qty=2, length_cm=120, width_cm=40, height_cm=30, package_type='Normal'),
                    m.RouteStop(day='2026-03-18', route_id=route_a.id, order_no='XLS-1', position=1),
                    m.RouteStop(day='2026-03-18', route_id=route_b.id, order_no='XLS-2', position=1),
                ]
            )
            s.commit()

        response = m.planner_export(month='2026-03')

        self.assertEqual(response.status_code, 200)
        self.assertIn('pedidos-2026-03.xlsx', response.headers['content-disposition'])

        async def _read_stream(streaming_response):
            chunks = []
            async for chunk in streaming_response.body_iterator:
                chunks.append(chunk)
            return b''.join(chunks)

        body = asyncio.run(_read_stream(response))
        wb = load_workbook(BytesIO(body))
        ws = wb.active

        self.assertEqual(ws['A1'].value, 'FECHA SALIDA')
        self.assertEqual(ws['B1'].value, 'FECHA ENTREGA')
        self.assertEqual(ws['K1'].value, 'IMPORTE (HT)')
        self.assertEqual(ws['L1'].value, 'PORTES')
        self.assertEqual(ws['M1'].value, 'OBSERVACIONES')
        self.assertEqual(ws['N1'].value, 'TOTAL RUTA')
        self.assertEqual(ws['O1'].value, 'COSTE RUTA')
        self.assertEqual(ws['P1'].value, '% COSTE')
        self.assertEqual(ws['A2'].value, '2026-03-18 - PORTUGAL')
        self.assertEqual(ws['N2'].value, '10,00 €')
        self.assertEqual(ws['O2'].value, '5,00 €')
        self.assertEqual(ws['P2'].value, '50%')
        self.assertEqual(ws['A3'].value, '18/03/2026')
        self.assertEqual(ws['B3'].value, '19/03/2026')
        self.assertEqual(ws['C3'].value, '111')
        self.assertEqual(ws['D3'].value, 'Cliente A')
        self.assertEqual(ws['E3'].value, 'Dir A 28001 - MADRID')
        self.assertEqual(ws['F3'].value, 'XLS-1')
        self.assertEqual(ws['K3'].value, '10,00 €')
        self.assertIn(ws['K4'].value, (None, ''))
        self.assertEqual(ws['A6'].value, '2026-03-18 - FRANCIA')
        self.assertEqual(ws['N6'].value, '20,00 €')
        self.assertEqual(ws['O6'].value, '8,00 €')
        self.assertEqual(ws['P6'].value, '40%')
        self.assertEqual(ws['F7'].value, 'XLS-2')
        self.assertEqual(ws['A9'].value, 'AGENCIA')
        self.assertEqual(ws['A10'].value, '24/03/2026')
        self.assertEqual(ws['B10'].value, '25/03/2026')
        self.assertEqual(ws['C10'].value, '999')
        self.assertEqual(ws['D10'].value, 'Cliente Agencia')
        self.assertEqual(ws['E10'].value, 'Dir Agencia 08001 - BARCELONA')
        self.assertEqual(ws['F10'].value, 'XLS-AG')
    def test_planner_warning_count_matches_route_day_operational_rules(self):
        ship_dt = m.datetime(2026, 3, 13)
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no="PW-1", source="manual", client_name="A", reference="REF-A", address_line="Dir 1", postal_city="28001 - MADRID", ship_date=ship_dt, phone="", geo_lon=1.0, geo_lat=1.0),
                    m.Order(order_no="PW-2", source="manual", client_name="B", reference="REF-B", address_line="Dir 2", postal_city="28002 - MADRID", ship_date=ship_dt, phone="600000002", info_text="llamar antes", geo_lon=2.0, geo_lat=2.0),
                    m.Order(order_no="PW-3", source="manual", client_name="C", reference="REF-C", address_line="Dir 3", postal_city="28003 - MADRID", ship_date=ship_dt, phone="600000003"),
                    m.Package(order_no="PW-1", qty=1, length_cm=100, width_cm=20, height_cm=10, package_type="Normal"),
                    m.Package(order_no="PW-2", qty=1, length_cm=100, width_cm=20, height_cm=10, package_type="Normal"),
                    m.Package(order_no="PW-3", qty=1, length_cm=100, width_cm=20, height_cm=10, package_type="Normal"),
                ]
            )
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/planner", "query_string": b"month=2026-03", "headers": []})
        response = m.planner(request, month="2026-03", holiday_date="2026-03-13")

        self.assertEqual(response.status_code, 200)
        day_cell = next(cell for cell in response.context["calendar_cells"] if cell.get("date") == "2026-03-13")
        self.assertEqual(day_cell["warnings"], 1)
        self.assertEqual(response.context["summary"]["total_warnings"], 1)

    def test_route_undeliver_bulk_clears_selected_orders(self):
        ship_dt = m.datetime(2026, 3, 23)
        delivery_dt = m.datetime(2026, 3, 24)
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no="RU-1", source="manual", client_name="A", address_line="Dir 1", postal_city="28001 - MADRID", ship_date=ship_dt, delivery_date=delivery_dt),
                    m.Order(order_no="RU-2", source="manual", client_name="B", address_line="Dir 2", postal_city="28002 - MADRID", ship_date=ship_dt, delivery_date=delivery_dt),
                ]
            )
            s.commit()

        request = _FakeRequest([
            ("order_no", "RU-1"),
            ("order_no", "RU-2"),
        ])
        response = asyncio.run(m.route_undeliver_bulk(request, "2026-03-23"))

        self.assertEqual(response.status_code, 303)
        self.assertIn("Entrega+quitada+en+2+pedidos", response.headers["location"])

        with Session(m.engine) as s:
            r1 = s.get(m.Order, "RU-1")
            r2 = s.get(m.Order, "RU-2")
            self.assertIsNone(r1.delivery_date)
            self.assertIsNone(r2.delivery_date)

    def test_route_move_bulk_moves_orders_and_clears_route_stops(self):
        ship_dt = m.datetime(2026, 3, 23)
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no="RM-1", source="manual", client_name="A", address_line="Dir 1", postal_city="28001 - MADRID", ship_date=ship_dt),
                    m.Order(order_no="RM-2", source="manual", client_name="B", address_line="Dir 2", postal_city="28002 - MADRID", ship_date=ship_dt),
                    m.RouteStop(day="2026-03-23", order_no="RM-1", position=1),
                    m.RouteStop(day="2026-03-23", order_no="RM-2", position=2),
                ]
            )
            s.commit()

        request = _FakeRequest([
            ("order_no", "RM-1"),
            ("order_no", "RM-2"),
            ("ship_date", "2026-03-25"),
        ])
        response = asyncio.run(m.route_move_bulk(request, "2026-03-23"))

        self.assertEqual(response.status_code, 303)
        self.assertIn("2+pedidos+movidos+a+25%2F03%2F2026", response.headers["location"])

        with Session(m.engine) as s:
            r1 = s.get(m.Order, "RM-1")
            r2 = s.get(m.Order, "RM-2")
            self.assertEqual(r1.ship_date.date().isoformat(), "2026-03-25")
            self.assertEqual(r2.ship_date.date().isoformat(), "2026-03-25")
            stops = s.execute(m.select(m.RouteStop).where(m.RouteStop.order_no.in_(["RM-1", "RM-2"]))).scalars().all()
            self.assertEqual(stops, [])

    def test_client_orders_page_and_bulk_ops_work(self):
        ship_dt = m.datetime(2026, 3, 26)
        delivery_dt = m.datetime(2026, 3, 27)
        with Session(m.engine) as s:
            client = m.Client(
                name="Cliente historial",
                client_no="064",
                phone="600111222",
                address_line="Rue Test 1",
                postal_city="75001 - PARIS",
                info_text="cliente de contado",
            )
            s.add(client)
            s.add_all(
                [
                    m.Order(order_no="CH-1", source="manual", client_code="064", client_name="Cliente historial", address_line="Rue Test 1", postal_city="75001 - PARIS"),
                    m.Order(order_no="CH-2", source="manual", client_code="064", client_name="Cliente historial", address_line="Rue Test 1", postal_city="75001 - PARIS", ship_date=ship_dt),
                    m.Order(order_no="CH-3", source="manual", client_code="064", client_name="Cliente historial", address_line="Rue Test 1", postal_city="75001 - PARIS", ship_date=ship_dt, delivery_date=delivery_dt),
                ]
            )
            s.commit()
            client_id = client.id

        request = Request({"type": "http", "method": "GET", "path": f"/clients/{client_id}/orders", "query_string": b"", "headers": []})
        response_page = m.client_orders_page(request, client_id, status="pending")

        self.assertEqual(response_page.status_code, 200)
        self.assertEqual(response_page.context["status_counts"]["all"], 3)
        self.assertEqual(response_page.context["status_counts"]["pending"], 1)
        self.assertEqual(response_page.context["status_counts"]["scheduled"], 1)
        self.assertEqual(response_page.context["status_counts"]["delivered"], 1)
        self.assertEqual(len(response_page.context["orders"]), 1)
        self.assertEqual(response_page.context["orders"][0].order_no, "CH-1")

        response_ship = asyncio.run(
            m.client_orders_ship_date_bulk(
                client_id,
                _FakeRequest([("order_no", "CH-1"), ("ship_date", "2026-03-28")]),
                status="pending",
            )
        )
        self.assertEqual(response_ship.status_code, 303)
        self.assertIn("Fecha+de+envio+actualizada+en+1+pedidos", response_ship.headers["location"])

        response_delivery = asyncio.run(
            m.client_orders_delivery_date_bulk(
                client_id,
                _FakeRequest([("order_no", "CH-2"), ("delivery_date", "2026-03-29")]),
                status="scheduled",
            )
        )
        self.assertEqual(response_delivery.status_code, 303)
        self.assertIn("Fecha+de+entrega+actualizada+en+1+pedidos", response_delivery.headers["location"])

        response_undeliver = asyncio.run(
            m.client_orders_undeliver_bulk(
                client_id,
                _FakeRequest([("order_no", "CH-3")]),
                status="delivered",
            )
        )
        self.assertEqual(response_undeliver.status_code, 303)
        self.assertIn("Entrega+quitada+en+1+pedidos", response_undeliver.headers["location"])

        with Session(m.engine) as s:
            ch1 = s.get(m.Order, "CH-1")
            ch2 = s.get(m.Order, "CH-2")
            ch3 = s.get(m.Order, "CH-3")
            self.assertEqual(ch1.ship_date.date().isoformat(), "2026-03-28")
            self.assertEqual(ch2.delivery_date.date().isoformat(), "2026-03-29")
            self.assertIsNone(ch3.delivery_date)

    def test_clients_delete_removes_client(self):
        with Session(m.engine) as s:
            client = m.Client(
                name="Cliente borrar",
                client_no="777",
                address_line="Rue Delete 1",
                postal_city="75002 - PARIS",
            )
            s.add(client)
            s.commit()
            client_id = client.id

        response = m.clients_delete(client_id)

        self.assertEqual(response.status_code, 303)
        self.assertIn("Cliente+borrado+correctamente", response.headers["location"])

        with Session(m.engine) as s:
            self.assertIsNone(s.get(m.Client, client_id))

    def test_clients_new_accepts_andorra_postal_city(self):
        response = m.clients_new(
            name='Cliente Andorra',
            client_no='AD500',
            phone='+376123456',
            address_line='Avinguda Meritxell 1',
            postal_city='AD-500 - ANDORRA LA VELLA',
            info_text='',
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn('Cliente+Cliente+Andorra+creado+correctamente', response.headers['location'])

        with Session(m.engine) as s:
            client = s.execute(m.select(m.Client).where(m.Client.name == 'Cliente Andorra')).scalar_one()
            self.assertEqual(client.postal_city, 'AD-500 - ANDORRA LA VELLA')

    def test_clients_new_rejects_missing_required_fields(self):
        response = m.clients_new(
            name='',
            client_no='100',
            phone='600000000',
            address_line='',
            postal_city='75001 - PARIS',
            info_text='',
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn('notice_type=error', response.headers['location'])
        self.assertIn('Nombre%2C+direccion+y+CP+%2F+Ciudad+son+obligatorios', response.headers['location'])

    def test_save_order_requires_delivery_date_when_delivered(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no='VAL-1',
                    source='manual',
                    client_name='Cliente',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                )
            )
            s.commit()

        response = m.save_order(
            order_no='VAL-1',
            order_no_new='VAL-1',
            reference='',
            client_code='',
            client_name='Cliente',
            phone='',
            info_text='',
            address_line='Calle 1',
            postal_city='28001 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-03-18',
            delivered='on',
            delivery_date='',
            next='/order/VAL-1/edit',
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn('notice_type=error', response.headers['location'])
        self.assertIn('fecha+de+entrega+es+obligatoria', response.headers['location'])

    def test_queue_assign_date_warns_when_ship_date_is_holiday(self):
        with Session(m.engine) as s:
            s.add(m.Holiday(day='2026-04-10'))
            s.add(m.Order(order_no='QHOL-1', source='manual', client_name='Cliente', address_line='Dir 1', postal_city='28001 - MADRID'))
            s.commit()

        response = m.queue_assign_date(order_no='QHOL-1', ship_date='2026-04-10')

        self.assertEqual(response.status_code, 303)
        self.assertIn('notice_type=info', response.headers['location'])
        self.assertIn('esta+marcada+como+festiva+para+clientes', response.headers['location'])

        with Session(m.engine) as s:
            order = s.get(m.Order, 'QHOL-1')
            self.assertEqual(order.ship_date.date().isoformat(), '2026-04-10')

    def test_save_order_warns_when_ship_date_is_holiday(self):
        with Session(m.engine) as s:
            s.add(m.Holiday(day='2026-04-11'))
            s.add(
                m.Order(
                    order_no='SHOL-1',
                    source='manual',
                    client_name='Cliente',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                )
            )
            s.commit()

        response = m.save_order(
            order_no='SHOL-1',
            order_no_new='SHOL-1',
            reference='REF-SHOL',
            client_code='',
            client_name='Cliente',
            phone='600000000',
            info_text='',
            address_line='Calle 1',
            postal_city='28001 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-04-11',
            delivered='',
            delivery_date='',
            next='/order/SHOL-1/edit',
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn('notice_type=info', response.headers['location'])
        self.assertIn('festiva+para+clientes', response.headers['location'])

    def test_route_day_exposes_info_operational_warnings(self):
        old_routing_service = m.routing_service
        m.routing_service = None
        m._configure_routers()
        try:
            ship_dt = m.datetime(2026, 4, 12)
            with Session(m.engine) as s:
                s.add_all(
                    [
                        m.Client(name='A', address_line='Dir cli 1', postal_city='28001 - MADRID', info_text='entregar por la manana'),
                        m.Order(order_no='WARN-1', source='manual', client_name='A', reference='REF-W1', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=ship_dt, phone='', info_text='llamar antes'),
                        m.Order(order_no='WARN-2', source='manual', client_name='B', reference='REF-W2', address_line='Dir 2', postal_city='28002 - MADRID', ship_date=ship_dt, phone='600123123', geo_lon=1.0, geo_lat=2.0),
                    ]
                )
                s.commit()

            request = Request({'type': 'http', 'method': 'GET', 'path': '/route/2026-04-12', 'query_string': b'', 'headers': []})
            response = m.route_day(request, '2026-04-12', month='2026-04')

            self.assertEqual(response.status_code, 200)
            self.assertIn('WARN-1', response.context['warnings_orders'])
            self.assertNotIn('Sin telefono', response.context['warning_details_by_order']['WARN-1'])
            self.assertIn('Info pedido: llamar antes', response.context['warning_details_by_order']['WARN-1'])
            self.assertIn('Info cliente: entregar por la manana', response.context['warning_details_by_order']['WARN-1'])
            self.assertNotIn('Sin geolocalizacion', response.context['warning_details_by_order']['WARN-1'])
            self.assertEqual(getattr(response.context['orders'][0], 'client_info_text', ''), 'entregar por la manana')
            self.assertNotIn('WARN-2', response.context['warnings_orders'])
        finally:
            m.routing_service = old_routing_service
            m._configure_routers()


    def test_orders_page_tolerates_duplicate_client_numbers(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Client(name='CLIENTE A', client_no='064', address_line='Rue 1', postal_city='75001 - PARIS'),
                    m.Client(name='CLIENTE B', client_no='064', address_line='Rue 2', postal_city='75002 - PARIS'),
                    m.Order(order_no='DUP-1', source='manual', client_code='064', client_name='CLIENTE B', reference='REF-DUP', address_line='Dir 1', postal_city='28001 - MADRID'),
                ]
            )
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/orders", "query_string": b"q=DUP-1", "headers": []})
        response = m.orders_page(request, q='DUP-1', status='all', ship_date='', delivery_date='')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['orders']), 1)
        self.assertEqual(response.context['orders'][0].order_no, 'DUP-1')

    def test_orders_page_paginates_fifteen_rows(self):
        with Session(m.engine) as s:
            s.add_all([
                m.Order(order_no=f'PAGE-{index:02d}', source='manual', client_name='Cliente paginado')
                for index in range(31)
            ])
            s.commit()

        request = Request({'type': 'http', 'method': 'GET', 'path': '/orders', 'query_string': b'page=2', 'headers': []})
        response = m.orders_page(request, q='Cliente paginado', page=2)

        self.assertEqual(response.context['results_total'], 31)
        self.assertEqual(response.context['page'], 2)
        self.assertEqual(response.context['total_pages'], 3)
        self.assertEqual(len(response.context['orders']), 15)

    def test_audit_keeps_only_order_changes_and_formats_route_details(self):
        from app import user_auth

        self.assertIsNone(user_auth._order_action('POST', '/admin/users', 303))
        self.assertEqual(
            user_auth._order_action('POST', '/routes/195/order-async', 303),
            'Guardó la planificación de pedidos de la ruta 195',
        )
        details = user_auth._friendly_order_details('/routes/195/order-async', {
            'pos_265537': ['1'],
            'alb_265537': ['1'],
            'route_km_265537': ['933'],
            'route_day_265537': ['J'],
            'route_time_265537': ['09:00'],
        })
        self.assertIn('265537: posición 1 · albarán preparado · 933 km · jueves · visita 09:00', details)
        self.assertNotIn('route_name=', details)

    def test_edit_order_prefers_best_name_match_when_client_code_is_generic(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Client(name='ALMA 2011 SL', client_no='ESP', address_line='C/LA FLAUTA MAGICA 54', postal_city='29006 - MALAGA'),
                    m.Client(name='VENTO LA MANCHA', client_no='ESP', address_line='CTRA PEDRO MUNOZ 17', postal_city='13700 - TOMELLOSO'),
                    m.Client(name='AITERAC FINESTRES S.L.', client_no='ESP', address_line='AVENIDA LES FLORS,1-B. POLIGONO FONTSANTA', postal_city='08970 - SANT JOAN DESPI'),
                    m.Order(order_no='AITERAC-1', source='manual', client_code='ESP', client_name='AITERAC', address_line='AVENIDA LES FLORS,1-B. POLIGONO FONTSANTA', postal_city='08970 - SANT JOAN DESPI'),
                    m.Order(order_no='VENTO-1', source='manual', client_code='ESP', client_name='vento', address_line='CTRA PEDRO MUNOZ 17', postal_city='13700 - TOMELLOSO'),
                ]
            )
            s.commit()

        request_a = Request({"type": "http", "method": "GET", "path": "/order/AITERAC-1/edit", "query_string": b"", "headers": []})
        response_a = m.edit_order(request_a, 'AITERAC-1')
        self.assertEqual(response_a.status_code, 200)
        self.assertEqual(response_a.context['client_match'].name, 'AITERAC FINESTRES S.L.')
        self.assertTrue(response_a.context['uses_habitual_address'])
        self.assertIn('SANT JOAN DESPI', response_a.context['client_address_text'])

        request_v = Request({"type": "http", "method": "GET", "path": "/order/VENTO-1/edit", "query_string": b"", "headers": []})
        response_v = m.edit_order(request_v, 'VENTO-1')
        self.assertEqual(response_v.status_code, 200)
        self.assertEqual(response_v.context['client_match'].name, 'VENTO LA MANCHA')
        self.assertTrue(response_v.context['uses_habitual_address'])
        self.assertIn('TOMELLOSO', response_v.context['client_address_text'])

    def test_orders_page_exposes_extended_operational_alerts(self):
        ship_dt = m.datetime(2026, 4, 21)
        with Session(m.engine) as s:
            s.add(m.Holiday(day='2026-04-21'))
            s.add(m.Client(name='Cliente alerta', address_line='Dir cli', postal_city='28001 - MADRID', info_text='cliente de contado'))
            s.add(
                m.Order(
                    order_no='ORD-ALERT',
                    source='manual',
                    client_name='Cliente alerta',
                    reference='REF-AL',
                    address_line='Dir pedido',
                    postal_city='28001 - MADRID',
                    ship_date=ship_dt,
                    phone='',
                    info_text='llamar antes',
                )
            )
            s.commit()

        request = Request({'type': 'http', 'method': 'GET', 'path': '/orders', 'query_string': b'q=Cliente%20alerta', 'headers': []})
        response = m.orders_page(request, q='Cliente alerta')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['results_total'], 1)
        order = response.context['orders'][0]
        self.assertTrue(getattr(order, 'is_holiday_ship_date', False))
        self.assertEqual(getattr(order, 'client_info_text', ''), 'cliente de contado')
        self.assertFalse(getattr(order, 'has_geo', True))

    def test_orders_page_filters_and_bulk_ship_date_work(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no='ORDS-1', source='manual', client_code='111', client_name='Cliente masivo', reference='REF-A', address_line='Dir 1', postal_city='28001 - MADRID'),
                    m.Order(order_no='ORDS-2', source='manual', client_code='111', client_name='Cliente masivo', reference='REF-B', address_line='Dir 2', postal_city='28002 - MADRID'),
                    m.Order(order_no='ORDS-3', source='manual', client_code='111', client_name='Cliente masivo', reference='REF-C', address_line='Dir 3', postal_city='28003 - MADRID', ship_date=m.datetime(2026, 4, 2)),
                    m.Order(order_no='ORDS-9', source='manual', client_code='999', client_name='Otro cliente', reference='REF-Z', address_line='Dir 9', postal_city='28009 - MADRID'),
                    m.RouteStop(day='2026-04-01', order_no='ORDS-1', position=1),
                ]
            )
            s.commit()

        request = Request({'type': 'http', 'method': 'GET', 'path': '/orders', 'query_string': b'q=Cliente%20masivo&status=pending', 'headers': []})
        response_page = m.orders_page(request, q='Cliente masivo', status='pending')

        self.assertEqual(response_page.status_code, 200)
        self.assertEqual(response_page.context['results_total'], 2)
        self.assertEqual([o.order_no for o in response_page.context['orders']], ['ORDS-1', 'ORDS-2'])

        response_bulk = asyncio.run(
            m.orders_ship_date_bulk(
                _FakeRequest([
                    ('order_no', 'ORDS-1'),
                    ('order_no', 'ORDS-2'),
                    ('ship_date', '2026-04-03'),
                    ('return_to', '/orders?q=Cliente%20masivo&status=pending'),
                ])
            )
        )

        self.assertEqual(response_bulk.status_code, 303)
        self.assertIn('Fecha+de+ruta+actualizada+en+2+pedidos', response_bulk.headers['location'])

        with Session(m.engine) as s:
            o1 = s.get(m.Order, 'ORDS-1')
            o2 = s.get(m.Order, 'ORDS-2')
            self.assertEqual(o1.ship_date.date().isoformat(), '2026-04-03')
            self.assertEqual(o2.ship_date.date().isoformat(), '2026-04-03')
            stops = s.execute(m.select(m.RouteStop).where(m.RouteStop.order_no.in_(['ORDS-1', 'ORDS-2']))).scalars().all()
            self.assertEqual(stops, [])

    def test_orders_delivery_and_undeliver_bulk_work(self):
        ship_dt = m.datetime(2026, 4, 4)
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no='ODL-1', source='manual', client_name='Cliente entregas', reference='DEL-A', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=ship_dt),
                    m.Order(order_no='ODL-2', source='manual', client_name='Cliente entregas', reference='DEL-B', address_line='Dir 2', postal_city='28002 - MADRID', ship_date=ship_dt),
                ]
            )
            s.commit()

        response_delivery = asyncio.run(
            m.orders_delivery_date_bulk(
                _FakeRequest([
                    ('order_no', 'ODL-1'),
                    ('order_no', 'ODL-2'),
                    ('delivery_date', '2026-04-05'),
                    ('return_to', '/orders?q=Cliente%20entregas&status=scheduled'),
                ])
            )
        )
        self.assertEqual(response_delivery.status_code, 303)
        self.assertIn('Fecha+de+entrega+actualizada+en+2+pedidos', response_delivery.headers['location'])

        with Session(m.engine) as s:
            o1 = s.get(m.Order, 'ODL-1')
            o2 = s.get(m.Order, 'ODL-2')
            self.assertEqual(o1.delivery_date.date().isoformat(), '2026-04-05')
            self.assertEqual(o2.delivery_date.date().isoformat(), '2026-04-05')

        response_undeliver = asyncio.run(
            m.orders_undeliver_bulk(
                _FakeRequest([
                    ('order_no', 'ODL-1'),
                    ('return_to', '/orders?q=Cliente%20entregas&status=delivered'),
                ])
            )
        )
        self.assertEqual(response_undeliver.status_code, 303)
        self.assertIn('Entrega+quitada+en+1+pedidos', response_undeliver.headers['location'])

        with Session(m.engine) as s:
            o1 = s.get(m.Order, 'ODL-1')
            o2 = s.get(m.Order, 'ODL-2')
            self.assertIsNone(o1.delivery_date)
            self.assertEqual(o2.delivery_date.date().isoformat(), '2026-04-05')

    def test_route_day_page_returns_expected_context(self):
        old_routing_service = m.routing_service
        m.routing_service = None
        m._configure_routers()
        try:
            ship_dt = m.datetime(2026, 3, 30)
            with Session(m.engine) as s:
                s.add(m.Holiday(day='2026-03-30'))
                s.add_all(
                    [
                        m.Order(order_no='DAY-1', source='manual', client_name='A', address_line='Dir comun', postal_city='28001 - MADRID', ship_date=ship_dt),
                        m.Order(order_no='DAY-2', source='manual', client_name='B', address_line='Dir comun', postal_city='28001 - MADRID', ship_date=ship_dt, reference=''),
                        m.Package(order_no='DAY-1', qty=2, length_cm=460, width_cm=20, height_cm=10, package_type='Normal'),
                        m.Package(order_no='DAY-2', qty=1, package_type='Normal'),
                        m.RouteStop(day='2026-03-30', order_no='DAY-2', position=1, route_day_code='L', route_time='08:30', route_km=120, route_segment_time='01:45', alb_ready=True),
                        m.RouteStop(day='2026-03-30', order_no='DAY-1', position=2, route_day_code='M', route_time='12:45', route_km=85, route_segment_time='00:55'),
                        m.RouteDayMeta(day='2026-03-30', return_to_base_km=33, route_cost=420, route_agency='DACHSER', route_name='Levante'),
                    ]
                )
                s.commit()

            request = Request({'type': 'http', 'method': 'GET', 'path': '/route/2026-03-30', 'query_string': b'', 'headers': []})
            response = m.route_day(request, '2026-03-30', month='2026-03')

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['total'], 2)
            self.assertEqual(response.context['packages'], 3)
            self.assertTrue(response.context['is_holiday'])
            self.assertEqual(response.context['current_positions']['DAY-2'], 1)
            self.assertEqual(response.context['current_positions']['DAY-1'], 2)
            self.assertEqual(response.context['current_stop_numbers']['DAY-2'], 1)
            self.assertEqual(response.context['current_stop_numbers']['DAY-1'], 1)
            self.assertEqual(response.context['current_route_days']['DAY-2'], 'L')
            self.assertEqual(response.context['current_route_times']['DAY-1'], '12:45')
            self.assertEqual(response.context['current_route_kms']['DAY-2'], '120')
            self.assertEqual(response.context['current_route_segment_times']['DAY-1'], '00:55')
            self.assertTrue(response.context['current_alb_ready']['DAY-2'])
            self.assertFalse(response.context['current_alb_ready']['DAY-1'])
            self.assertEqual(response.context['route_name'], 'Levante')
            self.assertEqual(response.context['return_to_base_km'], '33')
            self.assertEqual(response.context['route_cost'], '420')
            self.assertEqual(response.context['route_agency'], 'DACHSER')
            self.assertEqual(response.context['total_route_kms'], 238)
            self.assertTrue(getattr(response.context['orders'][1], 'has_long_package'))
            self.assertFalse(getattr(response.context['orders'][0], 'has_long_package'))
            self.assertIn('DAY-2', response.context['warnings_orders'])
        finally:
            m.routing_service = old_routing_service
            m._configure_routers()

    def test_route_day_destinations_returns_plain_text_lines(self):
        with Session(m.engine) as s:
            ship_dt = m.datetime(2026, 3, 31)
            s.add_all(
                [
                    m.Order(order_no='DST-1', source='manual', client_name='A', address_line='Rue A 1', postal_city='75001 - PARIS', ship_date=ship_dt),
                    m.Order(order_no='DST-2', source='manual', client_name='B', address_line='Rue B 2', postal_city='28001 - MADRID', ship_date=ship_dt),
                    m.RouteStop(day='2026-03-31', order_no='DST-2', position=1),
                    m.RouteStop(day='2026-03-31', order_no='DST-1', position=2),
                ]
            )
            s.commit()

        response = m.route_day_destinations('2026-03-31')

        self.assertEqual(response.status_code, 200)
        body = response.body.decode('utf-8').splitlines()
        self.assertEqual(body[0], 'Rue B 2, 28001 MADRID')
        self.assertEqual(body[1], 'Rue A 1, 75001 PARIS')

    def test_route_driver_sheet_returns_expected_totals(self):
        old_routing_service = m.routing_service
        m.routing_service = None
        m._configure_routers()
        try:
            ship_dt = m.datetime(2026, 4, 1)
            with Session(m.engine) as s:
                s.add_all(
                    [
                        m.Order(order_no='SHT-1', source='manual', client_name='Cliente 1', client_code='001', phone='+33111111111', address_line='Dir comun', postal_city='28001 - MADRID', ship_date=ship_dt, amount_ht='10', transport_fee='1'),
                        m.Order(order_no='SHT-2', source='manual', client_name='Cliente 2', client_code='002', phone='+33222222222', address_line='Dir comun', postal_city='28001 - MADRID', ship_date=ship_dt, amount_ht='20', transport_fee='2'),
                        m.Package(order_no='SHT-1', qty=2, length_cm=100, width_cm=20, height_cm=10, package_type='Normal'),
                        m.Package(order_no='SHT-1', qty=1, length_cm=80, width_cm=20, height_cm=10, package_type='Normal'),
                        m.Package(order_no='SHT-2', qty=1, length_cm=120, width_cm=30, height_cm=15, package_type='Cierre', package_info='Fragil'),
                        m.RouteStop(day='2026-04-01', order_no='SHT-2', position=1, route_day_code='L', route_time='08:15', route_km=125, route_segment_time='02:05', alb_ready=True),
                        m.RouteStop(day='2026-04-01', order_no='SHT-1', position=2, route_day_code='M', route_time='12:40', route_km=90, route_segment_time='01:25'),
                        m.RouteDayMeta(day='2026-04-01', return_to_base_km=30, route_name='PORTUGAL'),
                    ]
                )
                s.commit()

            request = Request({'type': 'http', 'method': 'GET', 'path': '/route/2026-04-01/driver-sheet', 'query_string': b'', 'headers': []})
            carga = m.route_driver_sheet(request, '2026-04-01', sheet_type='carga')
            self.assertEqual(carga.status_code, 200)
            self.assertEqual([c['label'] for c in carga.context['columns']], ['ORDEN', 'NUM', 'PALE', 'CLIENTE', 'DIRECCION', 'ALB', 'PEDIDO', 'BULT', 'L', 'AN', 'AL', 'OBSERVACIONES'])
            self.assertEqual(carga.context['rows'][0]['alb_show'], 'SI')
            self.assertEqual(carga.context['rows'][1]['alb_show'], '')

            taller = m.route_driver_sheet(request, '2026-04-01', sheet_type='taller')
            self.assertEqual(taller.status_code, 200)
            self.assertEqual([c['label'] for c in taller.context['columns']], ['ORDEN', 'NUM', 'CLIENTE', 'PEDIDO', 'BULT', 'L', 'AN', 'AL', 'OBSERVACIONES'])
            self.assertEqual(taller.context['rows'][0]['pedido'], 'SHT-2')

            response = m.route_driver_sheet(request, '2026-04-01', sheet_type='contabilidad')

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['total_orders'], 2)
            self.assertEqual(response.context['total_packages'], 4)
            self.assertEqual(response.context['total_route_kms'], 245)
            self.assertEqual(response.context['route_name'], 'PORTUGAL')
            self.assertEqual(len(response.context['rows']), 3)
            self.assertEqual(response.context['rows'][0]['pedido'], 'SHT-2')
            self.assertEqual(response.context['rows'][1]['pedido'], 'SHT-1')
            self.assertEqual(response.context['rows'][0]['orden_show'], '1')
            self.assertEqual(response.context['rows'][1]['orden_show'], '1')
            self.assertEqual(response.context['rows'][2]['orden_show'], '')

            seguimiento = m.route_driver_sheet(request, '2026-04-01', sheet_type='seguimiento')
            self.assertEqual(seguimiento.status_code, 200)
            self.assertEqual([c['label'] for c in seguimiento.context['columns']], ['NUM', 'CLIENTE', 'DIRECCION', 'TELEFONO', 'ORDEN', 'PEDIDO', 'BULT', 'L', 'AN', 'AL', 'KM TRAMO', 'TIEMPO TRAMO', 'DIA', 'HORA', 'OBSERVACIONES'])
            self.assertEqual(seguimiento.context['rows'][0]['pedido'], 'SHT-2')
            self.assertEqual(seguimiento.context['rows'][0]['orden_show'], '1')
            self.assertEqual(seguimiento.context['rows'][1]['orden_show'], '1')
            self.assertEqual(seguimiento.context['rows'][0]['km_tramo_show'], '125')
            self.assertEqual(seguimiento.context['rows'][0]['tiempo_tramo_show'], '02:05')
            self.assertEqual(seguimiento.context['rows'][0]['dia_show'], 'L')
            self.assertEqual(seguimiento.context['rows'][0]['hora_show'], '08:15')
            self.assertEqual(seguimiento.context['rows'][1]['km_tramo_show'], '90')
            self.assertEqual(seguimiento.context['rows'][1]['tiempo_tramo_show'], '01:25')
            self.assertEqual(seguimiento.context['rows'][1]['dia_show'], 'M')
            self.assertEqual(seguimiento.context['rows'][1]['hora_show'], '12:40')
        finally:
            m.routing_service = old_routing_service
            m._configure_routers()

    def test_parse_order_from_pdf_text_handles_accented_labels(self):
        parsed = pdfh.parse_order_from_pdf_text(
            """Ref. : REF TEST 123
Code Client : 000064
CLIENTE PRUEBA
Rue Exemple 1
75001 - PARIS
+33 6 12 34 56 78
Qte : 2
Qte : 3
Montant Total HT 99,00
Frais transport 0,00"""
        )

        self.assertEqual(parsed['reference'], 'REF TEST 123')
        self.assertEqual(parsed['client_code'], '064')
        self.assertEqual(parsed['client_name'], 'CLIENTE PRUEBA')
        self.assertEqual(parsed['phone'], '+33612345678')
        self.assertEqual(parsed['total_qte'], 5)
        self.assertTrue(parsed['amount_ht'].startswith('99,00'))
        self.assertTrue(parsed['transport_fee'].startswith('0,00'))

    def test_parse_order_from_pdf_text_fills_client_name_without_code_client(self):
        parsed = pdfh.parse_order_from_pdf_text(
            """CLIENTE SIN CODIGO, SL
Rue Exemple 1
75001 - PARIS
+33 6 12 34 56 78
Qte : 1
Montant Total HT 10,00
Frais transport 0,00"""
        )

        self.assertIsNone(parsed['client_code'])
        self.assertEqual(parsed['client_name'], 'CLIENTE SIN CODIGO, SL')

    def test_parse_order_from_pdf_text_prefers_special_delivery_address_block(self):
        parsed = pdfh.parse_order_from_pdf_text(
            """Code Client: 11292
GROUP A AND A, SARL
AVENUE MARCEAU, 87
92400 - COURBEVOIE
+33 645468620
Réf.: mulhouse Page 1 / 1
Qté: 1 242,09 €
Livraison: adresse spéciale Frais transport 35,00 €
3 rue de Lucelle Montant TVA 0,00 €
68100  - Mulhouse
 - +33 645468620
Montant Total HT 277,09 €
"""
        )

        self.assertEqual(parsed['reference'], 'MULHOUSE')
        self.assertEqual(parsed['address_line'], '3 rue de Lucelle')
        self.assertEqual(parsed['postal_city'], '68100  - Mulhouse')
        self.assertEqual(parsed['phone'], '+33645468620')
        self.assertTrue(parsed['transport_fee'].startswith('35,00'))

    def test_parse_order_from_pdf_text_prefers_lower_delivery_block_even_without_special_marker(self):
        parsed = pdfh.parse_order_from_pdf_text(
            """Code Client: 11292
GROUP A AND A, SARL
AVENUE MARCEAU, 87
92400 - COURBEVOIE
+33 645468620
Ref.: mulhouse Page 1 / 1
3 rue de Lucelle
68100 - Mulhouse
+33 645468620
Montant Total HT 277,09 €
"""
        )

        self.assertEqual(parsed['address_line'], '3 rue de Lucelle')
        self.assertEqual(parsed['postal_city'], '68100 - Mulhouse')

    def test_parse_order_from_pdf_text_leaves_address_empty_when_special_delivery_block_is_ambiguous(self):
        parsed = pdfh.parse_order_from_pdf_text(
            """Code Client: 11292
GROUP A AND A, SARL
AVENUE MARCEAU, 87
92400 - COURBEVOIE
+33 645468620
Réf.: mulhouse Page 1 / 1
Livraison: adresse spéciale Frais transport 35,00 €
Montant Total HT 277,09 €
"""
        )

        self.assertEqual(parsed['reference'], 'MULHOUSE')
        self.assertIsNone(parsed['address_line'])
        self.assertIsNone(parsed['postal_city'])

    def test_import_pdfs_creates_order_and_package_with_stubbed_parser(self):
        old_parse = m.parse_order_from_pdf
        try:
            pdf_path = m.PDF_INBOX / 'stub-order.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%stub\n')
            def _fake_parse(_pdf):
                return {
                    'order_no': 'IMP-1',
                    'reference': 'REF-IMP',
                    'client_code': '064',
                    'client_name': 'Cliente importado',
                    'phone': '600123123',
                    'address_line': 'Rue Import 1',
                    'postal_city': '75001 - PARIS',
                    'amount_ht': '99,00',
                    'transport_fee': '0,00',
                    'total_qte': 3,
                }

            m.parse_order_from_pdf = _fake_parse
            m._configure_routers()

            response = m.import_pdfs()

            self.assertEqual(response.status_code, 303)
            self.assertIn('Importacion+completada%3A+1+importados', response.headers['location'])

            with Session(m.engine) as s:
                order = s.get(m.Order, 'IMP-1')
                self.assertIsNotNone(order)
                self.assertEqual(order.client_name, 'Cliente importado')
                pkgs = s.execute(m.select(m.Package).where(m.Package.order_no == 'IMP-1').order_by(m.Package.id.asc())).scalars().all()
                self.assertEqual(len(pkgs), 3)
                self.assertTrue(all(pkg.qty == 1 for pkg in pkgs))
        finally:
            m.parse_order_from_pdf = old_parse
            m._configure_routers()
            for folder in (m.PDF_INBOX, m.PDF_PROCESSED, m.PDF_ERROR):
                for pdf in folder.glob('stub-order.pdf'):
                    pdf.unlink(missing_ok=True)

    def test_queue_assign_date_rejects_invalid_date(self):
        with Session(m.engine) as s:
            s.add(m.Order(order_no='QINV-1', source='manual', client_name='Cliente', address_line='Dir 1', postal_city='28001 - MADRID'))
            s.commit()

        response = m.queue_assign_date(order_no='QINV-1', ship_date='2026-02-31')

        self.assertEqual(response.status_code, 303)
        self.assertIn('notice_type=error', response.headers['location'])
        self.assertIn('Fecha+de+ruta+invalida', response.headers['location'])

        with Session(m.engine) as s:
            order = s.get(m.Order, 'QINV-1')
            self.assertIsNone(order.ship_date)

    def test_route_save_order_async_persists_positions(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no='RS-1', source='manual', client_name='A', address_line='Dir 1', postal_city='28001 - MADRID'),
                    m.Order(order_no='RS-2', source='manual', client_name='B', address_line='Dir 2', postal_city='28002 - MADRID'),
                ]
            )
            s.commit()

        request = _FakeRequest([
            ('pos_RS-1', '2'),
            ('pos_RS-2', '1'),
            ('route_day_RS-1', 'M'),
            ('route_day_RS-2', 'V'),
            ('route_time_RS-1', '12:45'),
            ('route_time_RS-2', '08:30'),
            ('route_km_RS-1', '125'),
            ('route_km_RS-2', '90'),
            ('route_segment_time_RS-1', '02:10'),
            ('route_segment_time_RS-2', '01:35'),
            ('alb_RS-2', '1'),
            ('return_to_base_km', '48'),
            ('route_cost', '375'),
            ('route_agency', 'SEUR'),
            ('route_name', 'Portugal'),
        ])
        response = asyncio.run(m.route_save_order_async(request, '2026-03-20', month='2026-03'))

        self.assertEqual(response.status_code, 303)
        self.assertIn('Orden+de+ruta+guardada', response.headers['location'])
        self.assertIn('month=2026-03', response.headers['location'])

        with Session(m.engine) as s:
            stops = s.execute(
                m.select(m.RouteStop).where(m.RouteStop.day == '2026-03-20').order_by(m.RouteStop.position.asc())
            ).scalars().all()
            self.assertEqual([(stop.order_no, stop.position) for stop in stops], [('RS-2', 1), ('RS-1', 2)])
            self.assertEqual((stops[0].route_day_code, stops[0].route_time), ('V', '08:30'))
            self.assertEqual((stops[1].route_day_code, stops[1].route_time), ('M', '12:45'))
            self.assertEqual((stops[0].route_km, stops[0].route_segment_time), (90, '01:35'))
            self.assertEqual((stops[1].route_km, stops[1].route_segment_time), (125, '02:10'))
            self.assertTrue(stops[0].alb_ready)
            self.assertFalse(stops[1].alb_ready)
            route_meta = s.get(m.RouteDayMeta, '2026-03-20')
            self.assertIsNotNone(route_meta)
            self.assertEqual(route_meta.return_to_base_km, 48)
            self.assertEqual(route_meta.route_cost, 375)
            self.assertEqual(route_meta.route_agency, 'SEUR')
            self.assertEqual(route_meta.route_name, 'Portugal')

    def test_route_toggle_contracted_persists_flag_and_keeps_summary_meta(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-03-24', sort_index=1, name='LEVANTE')
            s.add(route)
            s.commit()
            route_id = route.id

        request = _FakeRequest([
            ('return_to_base_km', '27'),
            ('route_cost', '180'),
            ('route_agency', 'TXT'),
            ('route_name', 'Portugal'),
        ])
        response_on = asyncio.run(m.route_toggle_contracted(request, route_id, month='2026-03'))

        self.assertEqual(response_on.status_code, 303)
        self.assertIn('Ruta+marcada+como+contratada', response_on.headers['location'])

        with Session(m.engine) as s:
            route = s.get(m.Route, route_id)
            route_meta = s.get(m.RouteDayMeta, '2026-03-24')
            self.assertTrue(route.is_contracted)
            self.assertEqual(route.name, 'Portugal')
            self.assertEqual(route.return_to_base_km, 27)
            self.assertEqual(route.route_cost, 180)
            self.assertEqual(route.route_agency, 'TXT')
            self.assertIsNotNone(route_meta)
            self.assertEqual(route_meta.route_name, 'Portugal')
            self.assertEqual(route_meta.return_to_base_km, 27)
            self.assertEqual(route_meta.route_cost, 180)
            self.assertEqual(route_meta.route_agency, 'TXT')

        response_off = asyncio.run(m.route_toggle_contracted(_FakeRequest([]), route_id, month='2026-03'))

        self.assertEqual(response_off.status_code, 303)
        self.assertIn('Ruta+desmarcada+como+contratada', response_off.headers['location'])

        with Session(m.engine) as s:
            route = s.get(m.Route, route_id)
            self.assertFalse(route.is_contracted)

    def test_use_client_address_applies_client_address(self):
        with Session(m.engine) as s:
            s.add(
                m.Client(
                    name='Cliente direccion',
                    client_no='321',
                    address_line='Rue Cliente 9',
                    postal_city='75009 - PARIS',
                )
            )
            s.add(
                m.Order(
                    order_no='ADDR-1',
                    source='manual',
                    client_code='321',
                    client_name='Cliente direccion',
                    address_line='Dir Antigua',
                    postal_city='28001 - MADRID',
                )
            )
            s.commit()

        response = m.use_client_address('ADDR-1', next='/order/ADDR-1/edit')

        self.assertEqual(response.status_code, 303)
        self.assertIn('Direccion+habitual+aplicada', response.headers['location'])

        with Session(m.engine) as s:
            order = s.get(m.Order, 'ADDR-1')
            self.assertEqual(order.address_line, 'Rue Cliente 9')
            self.assertEqual(order.postal_city, '75009 - PARIS')

    def test_clients_geocode_one_persists_coordinates_with_stub_service(self):
        class _StubRoutingService:
            @staticmethod
            def geocode_address(_query):
                return (2.3522, 48.8566)

        old_routing_service = m.routing_service
        m.routing_service = _StubRoutingService()
        m._configure_routers()
        try:
            with Session(m.engine) as s:
                client = m.Client(
                    name='Cliente geo',
                    client_no='654',
                    address_line='Rue Geo 1',
                    postal_city='75001 - PARIS',
                )
                s.add(client)
                s.commit()
                client_id = client.id

            response = m.clients_geocode_one(client_id, next='/clients')

            self.assertEqual(response.status_code, 303)
            self.assertIn('geolocalizado', response.headers['location'])

            with Session(m.engine) as s:
                client = s.get(m.Client, client_id)
                self.assertEqual(client.geo_lon, 2.3522)
                self.assertEqual(client.geo_lat, 48.8566)
                self.assertIn('Rue Geo 1', client.geo_query)
        finally:
            m.routing_service = old_routing_service
            m._configure_routers()

    def test_import_pdfs_moves_failed_pdf_to_error_folder(self):
        old_parse = m.parse_order_from_pdf
        try:
            pdf_path = m.PDF_INBOX / 'broken-order.pdf'
            pdf_path.write_bytes(b'%PDF-1.4\n%broken\n')
            def _broken_parse(_pdf):
                raise ValueError('boom')

            m.parse_order_from_pdf = _broken_parse
            m._configure_routers()

            response = m.import_pdfs()

            self.assertEqual(response.status_code, 303)
            self.assertIn('notice_type=error', response.headers['location'])
            self.assertIn('revisa+pdf_error', response.headers['location'])
            self.assertFalse((m.PDF_INBOX / 'broken-order.pdf').exists())
            self.assertTrue((m.PDF_ERROR / 'broken-order.pdf').exists())
        finally:
            m.parse_order_from_pdf = old_parse
            m._configure_routers()
            for folder in (m.PDF_INBOX, m.PDF_PROCESSED, m.PDF_ERROR):
                for pdf in folder.glob('broken-order.pdf'):
                    pdf.unlink(missing_ok=True)


    def test_create_manual_order_agency_keeps_order_out_of_routes(self):
        with Session(m.engine) as s:
            s.add_all([
                m.Route(day='2026-05-20', sort_index=1, name='Francia'),
                m.Route(day='2026-05-20', sort_index=2, name='Portugal'),
            ])
            s.commit()

        response = m.create_order(
            order_no='AG-NEW',
            reference='REF-AG',
            client_code='001',
            client_name='Cliente agencia',
            phone='600000000',
            info_text='',
            address_line='Calle Agencia 1',
            postal_city='28001 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-05-20',
            is_agency='1',
            next='',
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'AG-NEW')
            self.assertTrue(order.is_agency)
            self.assertEqual(order.ship_date.date().isoformat(), '2026-05-20')
            self.assertIsNone(order.route_id)

    def test_save_order_marking_agency_clears_route_and_route_stop(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-05-21', sort_index=1, name='Francia')
            s.add(route)
            s.flush()
            s.add(
                m.Order(
                    order_no='AG-SAVE',
                    source='manual',
                    client_name='Cliente agencia',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                    ship_date=m.datetime(2026, 5, 21),
                    route_id=route.id,
                )
            )
            s.add(m.RouteStop(day='2026-05-21', route_id=route.id, order_no='AG-SAVE', position=1))
            s.commit()

        response = m.save_order(
            order_no='AG-SAVE',
            order_no_new='AG-SAVE',
            reference='',
            client_code='',
            client_name='Cliente agencia',
            phone='',
            info_text='',
            address_line='Calle 1',
            postal_city='28001 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-05-21',
            is_agency='1',
            delivered='',
            delivery_date='',
            next='/order/AG-SAVE/edit',
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'AG-SAVE')
            self.assertTrue(order.is_agency)
            self.assertIsNone(order.route_id)
            stop = s.execute(m.select(m.RouteStop).where(m.RouteStop.order_no == 'AG-SAVE')).scalars().first()
            self.assertIsNone(stop)

    def test_queue_assign_date_keeps_agency_order_out_of_route(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no='AG-Q',
                    source='manual',
                    client_name='Cliente agencia',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                    is_agency=True,
                )
            )
            s.add_all([
                m.Route(day='2026-05-22', sort_index=1, name='Francia'),
                m.Route(day='2026-05-22', sort_index=2, name='Portugal'),
            ])
            s.commit()

        response = m.queue_assign_date(order_no='AG-Q', ship_date='2026-05-22')

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'AG-Q')
            self.assertTrue(order.is_agency)
            self.assertEqual(order.ship_date.date().isoformat(), '2026-05-22')
            self.assertIsNone(order.route_id)


    def test_move_whole_route_preserves_stop_data_and_reassigns_day(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-05-30', sort_index=1, name='Francia', return_to_base_km=88)
            s.add(route)
            s.flush()
            route_id = route.id
            s.add(
                m.Order(
                    order_no='MR-1',
                    source='manual',
                    client_name='Cliente 1',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                    ship_date=m.datetime(2026, 5, 30),
                    route_id=route_id,
                )
            )
            s.add(
                m.Order(
                    order_no='MR-2',
                    source='manual',
                    client_name='Cliente 2',
                    address_line='Calle 2',
                    postal_city='28002 - MADRID',
                    ship_date=m.datetime(2026, 5, 30),
                    route_id=route_id,
                )
            )
            s.add_all([
                m.RouteStop(day='2026-05-30', route_id=route_id, order_no='MR-1', position=1, route_day_code='L', route_time='08:30', route_km=120, route_segment_time='01:40'),
                m.RouteStop(day='2026-05-30', route_id=route_id, order_no='MR-2', position=2, route_day_code='M', route_time='10:15', route_km=95, route_segment_time='01:10'),
                m.Route(day='2026-05-31', sort_index=1, name='Portugal'),
            ])
            s.commit()

        response = m.route_move_route_by_route(route_id=route_id, target_day='2026-05-31', month='2026-05')

        self.assertEqual(response.status_code, 303)
        self.assertIn(f'/routes/{route_id}?month=2026-05', response.headers['location'])
        self.assertIn('Ruta+movida+a+31%2F05%2F2026', response.headers['location'])

        with Session(m.engine) as s:
            route = s.get(m.Route, route_id)
            self.assertEqual(route.day, '2026-05-31')
            self.assertEqual(route.sort_index, 2)
            order1 = s.get(m.Order, 'MR-1')
            order2 = s.get(m.Order, 'MR-2')
            self.assertEqual(order1.ship_date.date().isoformat(), '2026-05-31')
            self.assertEqual(order2.ship_date.date().isoformat(), '2026-05-31')
            stops = s.execute(m.select(m.RouteStop).where(m.RouteStop.route_id == route_id).order_by(m.RouteStop.position.asc())).scalars().all()
            self.assertEqual([stop.day for stop in stops], ['2026-05-31', '2026-05-31'])
            self.assertEqual(stops[0].route_day_code, 'L')
            self.assertEqual(stops[0].route_time, '08:30')
            self.assertEqual(stops[0].route_km, 120)
            self.assertEqual(stops[0].route_segment_time, '01:40')
            self.assertEqual(stops[1].route_day_code, 'M')
            self.assertEqual(stops[1].route_time, '10:15')

    def test_persyvex_update_imports_first_three_excel_columns(self):
        wb = Workbook()
        ws = wb.active
        ws.append(['Doc Vinculado ', 'Lotes Fab', 'Bloqueo Albarán', 'FabricadoSN', 'Fecha', 'FechaEntrega', 'Material recibido', 'Pedidos Compras', 'Número', 'Cliente', 'CliNombre', 'Nombre Comercial cliente', 'Obra'])
        ws.append(['Sí', False, False, False, datetime(2026, 5, 8), datetime(2026, 5, 18), None, None, 'PVX-1', 1, 'Cliente Uno', 'Comercial Uno', 'OBRA UNO'])
        ws.append(['Sí', False, False, False, '09/05/2026', datetime(2026, 5, 19), None, 'PEND 1/1', 'PVX-2', 2, 'Cliente Dos', 'Comercial Dos', 'OBRA DOS'])
        buffer = BytesIO()
        wb.save(buffer)

        response = asyncio.run(
            m.persyvex_update(_FakeUpload('persyvex.xlsx', buffer.getvalue()))
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            rows = s.execute(
                m.select(m.PersyvexRow).order_by(m.PersyvexRow.sort_index.asc(), m.PersyvexRow.id.asc())
            ).scalars().all()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0].pedido, 'PVX-1')
            self.assertEqual(rows[0].referencia, 'OBRA UNO')
            self.assertEqual(rows[0].cliente, 'Cliente Uno')
            self.assertEqual(rows[0].fecha, '08/05/2026')
            self.assertEqual(rows[0].prevision, '2026-05-18')
            self.assertEqual(rows[0].estado, 'Recibido')
            self.assertIsNone(rows[0].notas)
            self.assertEqual(rows[1].pedido, 'PVX-2')
            self.assertEqual(rows[1].referencia, 'OBRA DOS')
            self.assertEqual(rows[1].cliente, 'Cliente Dos')
            self.assertEqual(rows[1].fecha, '09/05/2026')
            self.assertEqual(rows[1].prevision, '2026-05-19')
            self.assertEqual(rows[1].estado, 'Procesado')
            self.assertEqual(rows[1].notas, 'PEND 1/1')

    def test_persyvex_update_preserves_editable_fields_for_existing_pedido(self):
        with Session(m.engine) as s:
            s.add(
                m.PersyvexRow(
                    pedido='PVX-1',
                    referencia='OBRA ANTIGUA',
                    cliente='Cliente Antiguo',
                    fecha='01/05/2026',
                    prevision='Martes',
                    estado='OK',
                    notas='Conservar',
                    sort_index=1,
                )
            )
            s.commit()

        wb = Workbook()
        ws = wb.active
        ws.append(['Doc Vinculado ', 'Lotes Fab', 'Bloqueo Albarán', 'FabricadoSN', 'Fecha', 'FechaEntrega', 'Material recibido', 'Pedidos Compras', 'Número', 'Cliente', 'CliNombre', 'Nombre Comercial cliente', 'Obra'])
        ws.append(['Sí', False, False, False, datetime(2026, 5, 10), datetime(2026, 5, 21), None, 'PEND 1/1', 'PVX-1', 3, 'Cliente Nuevo', 'Comercial Nuevo', 'OBRA NUEVA'])
        buffer = BytesIO()
        wb.save(buffer)

        response = asyncio.run(
            m.persyvex_update(_FakeUpload('persyvex.xlsx', buffer.getvalue()))
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            row = s.execute(m.select(m.PersyvexRow).where(m.PersyvexRow.pedido == 'PVX-1')).scalar_one()
            self.assertEqual(row.referencia, 'OBRA NUEVA')
            self.assertEqual(row.cliente, 'Cliente Nuevo')
            self.assertEqual(row.fecha, '10/05/2026')
            self.assertEqual(row.prevision, 'Martes')
            self.assertEqual(row.estado, 'Recibido')
            self.assertEqual(row.notas, 'Conservar')

    def test_persyvex_update_uses_fecha_entrega_as_default_prevision_when_empty(self):
        with Session(m.engine) as s:
            s.add(
                m.PersyvexRow(
                    pedido='PVX-EMPTY',
                    referencia='OBRA VIEJA',
                    cliente='Cliente Viejo',
                    fecha='01/05/2026',
                    prevision='',
                    estado='',
                    notas='',
                    sort_index=1,
                )
            )
            s.commit()

        wb = Workbook()
        ws = wb.active
        ws.append(['Doc Vinculado ', 'Lotes Fab', 'Bloqueo Albarán', 'FabricadoSN', 'Fecha', 'FechaEntrega', 'Material recibido', 'Pedidos Compras', 'Número', 'Cliente', 'CliNombre', 'Nombre Comercial cliente', 'Obra'])
        ws.append(['Sí', False, False, False, datetime(2026, 5, 11), datetime(2026, 5, 29), None, '', 'PVX-EMPTY', 10, 'Cliente Nuevo', 'Comercial Nuevo', 'OBRA NUEVA'])
        buffer = BytesIO()
        wb.save(buffer)

        response = asyncio.run(
            m.persyvex_update(_FakeUpload('persyvex.xlsx', buffer.getvalue()))
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            row = s.execute(m.select(m.PersyvexRow).where(m.PersyvexRow.pedido == 'PVX-EMPTY')).scalar_one()
            self.assertEqual(row.prevision, '2026-05-29')

    def test_persyvex_update_sets_estado_procesado_when_notas_comes_from_excel(self):
        wb = Workbook()
        ws = wb.active
        ws.append(['Doc Vinculado ', 'Lotes Fab', 'Bloqueo Albarán', 'FabricadoSN', 'Fecha', 'FechaEntrega', 'Material recibido', 'Pedidos Compras', 'Número', 'Cliente', 'CliNombre', 'Nombre Comercial cliente', 'Obra'])
        ws.append(['Sí', False, False, False, datetime(2026, 5, 12), datetime(2026, 5, 30), None, 'COMPRA OK', 'PVX-PROC', 30, 'Cliente Proc', 'Comercial Proc', 'OBRA PROC'])
        buffer = BytesIO()
        wb.save(buffer)

        response = asyncio.run(
            m.persyvex_update(_FakeUpload('persyvex.xlsx', buffer.getvalue()))
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            row = s.execute(m.select(m.PersyvexRow).where(m.PersyvexRow.pedido == 'PVX-PROC')).scalar_one()
            self.assertEqual(row.notas, 'COMPRA OK')
            self.assertEqual(row.estado, 'Procesado')

    def test_persyvex_page_orders_rows_by_prevision_ascending(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.PersyvexRow(pedido='PVX-3', referencia='OBRA 3', cliente='Cliente 3', fecha='10/05/2026', prevision='2026-05-30', estado='Recibido', sort_index=3),
                    m.PersyvexRow(pedido='PVX-1', referencia='OBRA 1', cliente='Cliente 1', fecha='08/05/2026', prevision='2026-05-20', estado='Procesado', sort_index=1),
                    m.PersyvexRow(pedido='PVX-2', referencia='OBRA 2', cliente='Cliente 2', fecha='09/05/2026', prevision='2026-05-25', estado='En produccion', sort_index=2),
                ]
            )
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/persyvex", "query_string": b"", "headers": []})
        response = m.persyvex_page(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row.pedido for row in response.context['rows']], ['PVX-1', 'PVX-2', 'PVX-3'])

    def test_persyvex_page_filters_rows_by_estado(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.PersyvexRow(pedido='PVX-A', referencia='OBRA A', cliente='Cliente A', fecha='08/05/2026', prevision='2026-05-20', estado='Recibido', sort_index=1),
                    m.PersyvexRow(pedido='PVX-B', referencia='OBRA B', cliente='Cliente B', fecha='09/05/2026', prevision='2026-05-21', estado='Procesado', sort_index=2),
                    m.PersyvexRow(pedido='PVX-C', referencia='OBRA C', cliente='Cliente C', fecha='10/05/2026', prevision='2026-05-22', estado='En produccion', sort_index=3),
                ]
            )
            s.commit()

        request = Request({"type": "http", "method": "GET", "path": "/persyvex", "query_string": b"status_filter=Procesado", "headers": []})
        response = m.persyvex_page(request, status_filter='Procesado')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['status_filter'], 'Procesado')
        self.assertEqual([row.pedido for row in response.context['rows']], ['PVX-B'])

    def test_persyvex_save_updates_editable_fields(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.PersyvexRow(pedido='PVX-1', referencia='OBRA 1', cliente='Cliente 1', fecha='08/05/2026', sort_index=1),
                    m.PersyvexRow(pedido='PVX-2', referencia='OBRA 2', cliente='Cliente 2', fecha='09/05/2026', sort_index=2),
                ]
            )
            s.commit()
            rows = s.execute(
                m.select(m.PersyvexRow).order_by(m.PersyvexRow.sort_index.asc(), m.PersyvexRow.id.asc())
            ).scalars().all()
            row_1_id = rows[0].id
            row_2_id = rows[1].id

        response = asyncio.run(
            m.persyvex_save(
                _FakeRequest(
                    [
                        (f'prevision_{row_1_id}', '2026-05-19'),
                        (f'estado_{row_1_id}', 'Procesado'),
                        (f'notas_{row_1_id}', 'Revisar documentacion'),
                        (f'prevision_{row_2_id}', '2026-05-20'),
                        (f'estado_{row_2_id}', 'En produccion'),
                        (f'notas_{row_2_id}', 'Todo listo'),
                    ]
                )
            )
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            row_1 = s.get(m.PersyvexRow, row_1_id)
            row_2 = s.get(m.PersyvexRow, row_2_id)
            self.assertEqual(row_1.prevision, '2026-05-19')
            self.assertEqual(row_1.estado, 'Procesado')
            self.assertEqual(row_1.notas, 'Revisar documentacion')
            self.assertEqual(row_2.prevision, '2026-05-20')
            self.assertEqual(row_2.estado, 'En produccion')
            self.assertEqual(row_2.notas, 'Todo listo')

    def test_persyvex_delete_removes_only_selected_rows(self):
        with Session(m.engine) as s:
            s.add_all(
                [
                    m.PersyvexRow(pedido='PVX-1', referencia='OBRA 1', cliente='Cliente 1', fecha='08/05/2026', sort_index=1),
                    m.PersyvexRow(pedido='PVX-2', referencia='OBRA 2', cliente='Cliente 2', fecha='09/05/2026', sort_index=2),
                    m.PersyvexRow(pedido='PVX-3', referencia='OBRA 3', cliente='Cliente 3', fecha='10/05/2026', sort_index=3),
                ]
            )
            s.commit()
            rows = s.execute(
                m.select(m.PersyvexRow).order_by(m.PersyvexRow.sort_index.asc(), m.PersyvexRow.id.asc())
            ).scalars().all()
            row_1_id = rows[0].id
            row_3_id = rows[2].id

        response = asyncio.run(
            m.persyvex_delete(
                _FakeRequest(
                    [
                        ('selected_row', str(row_1_id)),
                        ('selected_row', str(row_3_id)),
                    ]
                )
            )
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            remaining = s.execute(
                m.select(m.PersyvexRow).order_by(m.PersyvexRow.sort_index.asc(), m.PersyvexRow.id.asc())
            ).scalars().all()
            self.assertEqual([row.pedido for row in remaining], ['PVX-2'])

    def test_persyvex_enrutar_button_route_is_clickable(self):
        with Session(m.engine) as s:
            s.add(
                m.Client(
                    name='Cliente Ruta',
                    client_no='CR-1',
                    phone='600111222',
                    address_line='Calle Ruta 1',
                    postal_city='28001 - MADRID',
                )
            )
            s.commit()

        with Session(m.engine) as s:
            s.add(
                m.PersyvexRow(
                    pedido='PVX-ROUTE',
                    referencia='OBRA RUTA',
                    cliente='Cliente Ruta',
                    fecha='12/05/2026',
                    prevision='2026-05-21',
                    sort_index=1,
                )
            )
            s.commit()
            row = s.execute(m.select(m.PersyvexRow).where(m.PersyvexRow.pedido == 'PVX-ROUTE')).scalar_one()
            row_id = row.id

        response = asyncio.run(
            m.persyvex_enrutar(
                _FakeRequest(
                    [
                        ('row_id', str(row_id)),
                    ]
                )
            )
        )

        self.assertEqual(response.status_code, 303)
        location = response.headers['location']
        self.assertIn('/order/new?', location)
        parsed = parse_qs(urlparse(location).query)
        self.assertEqual(parsed.get('order_no', [''])[0], 'PVX-ROUTE')
        self.assertEqual(parsed.get('reference', [''])[0], 'OBRA RUTA')
        self.assertEqual(parsed.get('client_name', [''])[0], 'Cliente Ruta')
        self.assertEqual(parsed.get('client_code', [''])[0], 'CR-1')
        self.assertEqual(parsed.get('phone', [''])[0], '600111222')
        self.assertEqual(parsed.get('address_line', [''])[0], 'Calle Ruta 1')
        self.assertEqual(parsed.get('postal_city', [''])[0], '28001 - MADRID')
        self.assertEqual(parsed.get('ship_date', [''])[0], '2026-05-21')
        self.assertEqual(parsed.get('persyvex_row_id', [''])[0], str(row_id))

    def test_persyvex_enrutar_without_client_match_marks_manual_fields(self):
        with Session(m.engine) as s:
            s.add(
                m.PersyvexRow(
                    pedido='PVX-NOMATCH',
                    referencia='OBRA X',
                    cliente='Cliente Desconocido',
                    fecha='12/05/2026',
                    prevision='2026-05-22',
                    sort_index=1,
                )
            )
            s.commit()
            row = s.execute(m.select(m.PersyvexRow).where(m.PersyvexRow.pedido == 'PVX-NOMATCH')).scalar_one()
            row_id = row.id

        response = asyncio.run(
            m.persyvex_enrutar(
                _FakeRequest(
                    [
                        ('row_id', str(row_id)),
                    ]
                )
            )
        )

        self.assertEqual(response.status_code, 303)
        parsed = parse_qs(urlparse(response.headers['location']).query)
        self.assertEqual(parsed.get('phone', [''])[0], 'METER EN MANUAL')
        self.assertEqual(parsed.get('address_line', [''])[0], 'METER EN MANUAL')
        self.assertEqual(parsed.get('postal_city', [''])[0], 'METER EN MANUAL')

    def test_create_order_from_persyvex_deletes_source_row_on_success(self):
        with Session(m.engine) as s:
            s.add(
                m.PersyvexRow(
                    pedido='PVX-CREATE',
                    referencia='OBRA CREATE',
                    cliente='Cliente Create',
                    fecha='12/05/2026',
                    prevision='2026-05-23',
                    sort_index=1,
                )
            )
            s.commit()
            row = s.execute(m.select(m.PersyvexRow).where(m.PersyvexRow.pedido == 'PVX-CREATE')).scalar_one()
            row_id = row.id

        response = m.create_order(
            order_no='PVX-CREATE',
            reference='OBRA CREATE',
            client_code='',
            client_name='Cliente Create',
            phone='600000000',
            info_text='',
            address_line='Calle 1',
            postal_city='28001 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-05-23',
            is_agency='',
            next='/persyvex',
            target_route_id='',
            persyvex_row_id=str(row_id),
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'PVX-CREATE')
            self.assertIsNotNone(order)
            source_row = s.get(m.PersyvexRow, row_id)
            self.assertIsNone(source_row)


    def test_delete_route_by_route_removes_empty_route_and_resequences_same_day_routes(self):
        with Session(m.engine) as s:
            route_a = m.Route(day='2026-05-10', sort_index=1, name='Francia')
            route_b = m.Route(day='2026-05-10', sort_index=2, name='Portugal')
            s.add_all([route_a, route_b])
            s.commit()
            route_a_id = route_a.id
            route_b_id = route_b.id

        response = m.route_delete_by_route(route_b_id, month='2026-05')

        self.assertEqual(response.status_code, 303)
        self.assertIn(f'/routes/{route_a_id}?month=2026-05', response.headers['location'])
        self.assertIn('Ruta+borrada+correctamente', response.headers['location'])

        with Session(m.engine) as s:
            self.assertIsNotNone(s.get(m.Route, route_a_id))
            self.assertIsNone(s.get(m.Route, route_b_id))
            remaining = s.get(m.Route, route_a_id)
            self.assertEqual(remaining.sort_index, 1)

    def test_delete_empty_route_is_not_recreated_from_legacy_meta(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-05-12', sort_index=1, name='borrar xxx')
            s.add(route)
            s.add(m.RouteDayMeta(day='2026-05-12', route_name='borrar xxx', return_to_base_km=12))
            s.commit()
            route_id = route.id

        response = m.route_delete_by_route(route_id, month='2026-05')
        self.assertEqual(response.status_code, 303)

        m._seed_default_routes_from_existing_data()

        with Session(m.engine) as s:
            remaining = s.execute(m.select(m.Route).where(m.Route.day == '2026-05-12')).scalars().all()
            self.assertEqual(remaining, [])
            self.assertIsNone(s.get(m.RouteDayMeta, '2026-05-12'))

    def test_delete_empty_route_clears_orphan_route_stops_and_is_not_recreated(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-05-13', sort_index=1, name='borrar xxx')
            s.add(route)
            s.flush()
            s.add(m.RouteStop(day='2026-05-13', order_no='LEGACY-STOP', route_id=None, position=1))
            s.commit()
            route_id = route.id

        response = m.route_delete_by_route(route_id, month='2026-05')
        self.assertEqual(response.status_code, 303)

        m._seed_default_routes_from_existing_data()

        with Session(m.engine) as s:
            remaining = s.execute(m.select(m.Route).where(m.Route.day == '2026-05-13')).scalars().all()
            self.assertEqual(remaining, [])
            orphan_stops = s.execute(m.select(m.RouteStop).where(m.RouteStop.day == '2026-05-13')).scalars().all()
            self.assertEqual(orphan_stops, [])


    def test_delete_route_by_route_rejects_non_empty_route(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-05-11', sort_index=1, name='Francia')
            s.add(route)
            s.flush()
            s.add(
                m.Order(
                    order_no='DELR-1',
                    source='manual',
                    client_name='Cliente',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                    ship_date=m.datetime(2026, 5, 11),
                    route_id=route.id,
                )
            )
            s.commit()
            route_id = route.id

        response = m.route_delete_by_route(route_id, month='2026-05')

        self.assertEqual(response.status_code, 303)
        self.assertIn(f'/routes/{route_id}?month=2026-05', response.headers['location'])
        self.assertIn('Solo+se+pueden+borrar+rutas+vacias', response.headers['location'])

        with Session(m.engine) as s:
            self.assertIsNotNone(s.get(m.Route, route_id))


    def test_queue_assign_date_prompts_for_route_when_day_has_multiple_routes(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no='QMR-1',
                    source='manual',
                    client_name='Cliente rutas',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                )
            )
            s.add_all(
                [
                    m.Route(day='2026-05-02', sort_index=1, name='Francia'),
                    m.Route(day='2026-05-02', sort_index=2, name='Portugal'),
                ]
            )
            s.commit()

        response = m.queue_assign_date(order_no='QMR-1', ship_date='2026-05-02')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['title'], 'Selecciona la ruta destino')
        self.assertEqual(len(response.context['routes']), 2)
        self.assertEqual([r['label'] for r in response.context['routes']], ['Francia', 'Portugal'])

        with Session(m.engine) as s:
            order = s.get(m.Order, 'QMR-1')
            self.assertIsNone(order.ship_date)
            self.assertIsNone(order.route_id)

    def test_queue_assign_date_uses_selected_route_when_provided(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no='QMR-2',
                    source='manual',
                    client_name='Cliente rutas',
                    address_line='Calle 1',
                    postal_city='28001 - MADRID',
                )
            )
            route_a = m.Route(day='2026-05-02', sort_index=1, name='Francia')
            route_b = m.Route(day='2026-05-02', sort_index=2, name='Portugal')
            s.add_all([route_a, route_b])
            s.commit()
            route_b_id = route_b.id

        response = m.queue_assign_date(order_no='QMR-2', ship_date='2026-05-02', target_route_id=str(route_b_id))

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'QMR-2')
            self.assertEqual(order.ship_date.date().isoformat(), '2026-05-02')
            self.assertEqual(order.route_id, route_b_id)

    def test_save_order_prompts_for_route_and_persists_selected_route(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no='SMR-1',
                    source='manual',
                    client_name='Cliente multi',
                    address_line='Calle 9',
                    postal_city='28009 - MADRID',
                )
            )
            route_a = m.Route(day='2026-05-03', sort_index=1, name='Levante')
            route_b = m.Route(day='2026-05-03', sort_index=2, name='Portugal')
            s.add_all([route_a, route_b])
            s.commit()
            route_b_id = route_b.id

        prompt_response = m.save_order(
            order_no='SMR-1',
            order_no_new='SMR-1',
            reference='REF-SMR',
            client_code='',
            client_name='Cliente multi',
            phone='600000000',
            info_text='',
            address_line='Calle 9',
            postal_city='28009 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-05-03',
            delivered='',
            delivery_date='',
            next='/order/SMR-1/edit',
        )

        self.assertEqual(prompt_response.status_code, 200)
        self.assertEqual(len(prompt_response.context['routes']), 2)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'SMR-1')
            self.assertIsNone(order.ship_date)
            self.assertIsNone(order.route_id)

        save_response = m.save_order(
            order_no='SMR-1',
            order_no_new='SMR-1',
            reference='REF-SMR',
            client_code='',
            client_name='Cliente multi',
            phone='600000000',
            info_text='',
            address_line='Calle 9',
            postal_city='28009 - MADRID',
            amount_ht='',
            transport_fee='',
            ship_date='2026-05-03',
            delivered='',
            delivery_date='',
            next='/order/SMR-1/edit',
            target_route_id=str(route_b_id),
        )

        self.assertEqual(save_response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'SMR-1')
            self.assertEqual(order.ship_date.date().isoformat(), '2026-05-03')
            self.assertEqual(order.route_id, route_b_id)



    def test_statistics_page_builds_period_summary_and_client_ranking(self):
        with Session(m.engine) as s:
            route_mar = m.Route(day='2026-03-15', sort_index=1, name='MARZO')
            route_apr = m.Route(day='2026-04-10', sort_index=1, name='ABRIL')
            s.add_all([route_mar, route_apr])
            s.flush()
            s.add_all(
                [
                    m.Order(order_no='STAT-1', source='manual', client_code='001', client_name='CLIENTE UNO', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=m.datetime(2026, 4, 10), amount_ht='100,00 €', transport_fee='10,00 €', route_id=route_apr.id),
                    m.Order(order_no='STAT-2', source='manual', client_code='001', client_name='CLIENTE UNO', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=m.datetime(2026, 4, 10), delivery_date=m.datetime(2026, 4, 11), amount_ht='200,50 €', transport_fee='0,00 €', route_id=route_apr.id),
                    m.Order(order_no='STAT-3', source='manual', client_code='002', client_name='CLIENTE DOS', address_line='Dir 2', postal_city='28002 - MADRID', ship_date=m.datetime(2026, 4, 12), amount_ht='50,00 €', transport_fee='5,00 €', is_agency=True),
                    m.Order(order_no='STAT-4', source='manual', client_code='003', client_name='CLIENTE TRES', address_line='Dir 3', postal_city='28003 - MADRID', ship_date=m.datetime(2026, 3, 15), amount_ht='75,00 €', transport_fee='2,50 €', route_id=route_mar.id),
                ]
            )
            s.add_all(
                [
                    m.Package(order_no='STAT-1', qty=2),
                    m.Package(order_no='STAT-2', qty=3),
                    m.Package(order_no='STAT-3', qty=1),
                    m.Package(order_no='STAT-4', qty=4),
                ]
            )
            s.commit()

        request = Request({'type': 'http', 'method': 'GET', 'path': '/statistics', 'query_string': b'year=2026&month=4', 'headers': []})
        response = m.statistics_page(request, year=2026, month='4')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['summary']['routes'], 1)
        self.assertEqual(response.context['summary']['orders'], 3)
        self.assertEqual(response.context['summary']['agency_orders'], 1)
        self.assertEqual(response.context['summary']['packages'], 6)
        self.assertEqual(response.context['summary']['clients_unique'], 2)
        self.assertEqual(response.context['summary']['amount_total_show'], '350,50 €')
        self.assertEqual(response.context['summary']['fee_total_show'], '15,00 €')
        self.assertEqual(response.context['sort_by'], 'amount_total')
        self.assertEqual(response.context['client_view'], 'all')
        self.assertEqual(response.context['chart_metric'], 'orders')

        march_row = next(row for row in response.context['monthly_rows'] if row['month_no'] == 3)
        april_row = next(row for row in response.context['monthly_rows'] if row['month_no'] == 4)
        self.assertEqual(march_row['orders'], 1)
        self.assertEqual(march_row['routes'], 1)
        self.assertEqual(april_row['orders'], 3)
        self.assertEqual(april_row['routes'], 1)
        self.assertEqual(april_row['agency_orders'], 1)
        self.assertGreater(april_row['chart_width_pct'], march_row['chart_width_pct'])
        self.assertEqual(april_row['chart_value_show'], '3')

        self.assertEqual(response.context['client_rows'][0]['client_name'], 'CLIENTE UNO')
        self.assertEqual(response.context['client_rows'][0]['orders'], 2)
        self.assertEqual(response.context['client_rows'][0]['packages'], 5)
        self.assertEqual(response.context['client_rows'][0]['amount_total_show'], '300,50 €')

        response_by_packages = m.statistics_page(request, year=2026, month='4', sort_by='packages', client_view='top10', chart_metric='amount_total')
        self.assertEqual(response_by_packages.context['sort_by'], 'packages')
        self.assertEqual(response_by_packages.context['client_view'], 'top10')
        self.assertEqual(response_by_packages.context['chart_metric'], 'amount_total')
        self.assertEqual(response_by_packages.context['client_rows'][0]['client_name'], 'CLIENTE UNO')
        self.assertLessEqual(len(response_by_packages.context['client_rows']), 10)
        self.assertEqual(response_by_packages.context['client_rows'][0]['chart_value_show'], '5')
        self.assertEqual(next(row for row in response_by_packages.context['monthly_rows'] if row['month_no'] == 4)['chart_value_show'], '350,50 €')

    def test_statistics_page_handles_empty_data_without_error(self):
        request = Request({'type': 'http', 'method': 'GET', 'path': '/statistics', 'query_string': b'year=2026', 'headers': []})
        response = m.statistics_page(request, year=2026)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['summary']['orders'], 0)
        self.assertEqual(len(response.context['monthly_rows']), 12)
        self.assertEqual(response.context['client_rows'], [])

    def test_transport_page_lists_routes_and_applies_filters(self):
        with Session(m.engine) as s:
            route_a = m.Route(day='2026-06-10', sort_index=1, name='PORTUGAL', route_cost=100, route_agency='TXT', return_to_base_km=50)
            route_b = m.Route(day='2026-06-11', sort_index=1, name='FRANCIA')
            route_c = m.Route(day='2026-06-12', sort_index=1, name='LEVANTE', route_cost=50)
            s.add_all([route_a, route_b, route_c])
            s.flush()
            s.add_all([
                m.RouteStop(day='2026-06-10', order_no='TR-1', route_id=route_a.id, position=1, route_km=100),
                m.RouteStop(day='2026-06-10', order_no='TR-2', route_id=route_a.id, position=2, route_km=150),
            ])
            s.add_all(
                [
                    m.Order(order_no='TR-1', source='manual', client_name='Cliente 1', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=m.datetime(2026, 6, 10), amount_ht='600,00 ?', route_id=route_a.id),
                    m.Order(order_no='TR-2', source='manual', client_name='Cliente 2', address_line='Dir 2', postal_city='28002 - MADRID', ship_date=m.datetime(2026, 6, 10), amount_ht='400,00 ?', route_id=route_a.id),
                    m.Order(order_no='TR-3', source='manual', client_name='Cliente 3', address_line='Dir 3', postal_city='28003 - MADRID', ship_date=m.datetime(2026, 6, 11), amount_ht='0,00 ?', route_id=route_b.id),
                ]
            )
            s.commit()

        request = Request({'type': 'http', 'method': 'GET', 'path': '/transport', 'query_string': b'', 'headers': []})
        response = m.transport_page(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['title'], 'Transporte')
        self.assertEqual(len(response.context['rows']), 3)
        first = response.context['rows'][0]
        self.assertEqual(first['date'], '2026-06-10')
        self.assertEqual(first['route_name'], 'PORTUGAL')
        portugal = next(row for row in response.context['rows'] if row['route_name'] == 'PORTUGAL')
        self.assertEqual(portugal['amount_show'], f'1.000,00 {chr(8364)}')
        self.assertEqual(portugal['cost_show'], f'100,00 {chr(8364)}')
        self.assertEqual(portugal['agency'], 'TXT')
        self.assertEqual(portugal['kms_show'], '300')
        self.assertEqual(portugal['percentage_show'], '10%')
        self.assertEqual(response.context['summary']['routes'], 3)
        self.assertEqual(response.context['summary']['amount_show'], f'1.000,00 {chr(8364)}')
        self.assertEqual(response.context['summary']['cost_show'], f'150,00 {chr(8364)}')
        self.assertEqual(response.context['summary']['percentage_show'], '15%')
        self.assertEqual(response.context['rows'][0]['amount_show'], f'1.000,00 {chr(8364)}')

        filtered = m.transport_page(request, date_from='2026-06-10', date_to='2026-06-11', with_amount='1', with_cost='1')
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(len(filtered.context['rows']), 1)
        self.assertEqual(filtered.context['rows'][0]['route_name'], 'PORTUGAL')
        self.assertTrue(filtered.context['with_amount'])
        self.assertTrue(filtered.context['with_cost'])
        self.assertEqual(filtered.context['date_from'], '2026-06-10')
        self.assertEqual(filtered.context['date_to'], '2026-06-11')

    def test_transport_print_page_uses_selected_routes_only(self):
        with Session(m.engine) as s:
            route_a = m.Route(day='2026-06-10', sort_index=1, name='PORTUGAL', route_cost=100, route_agency='TXT')
            route_b = m.Route(day='2026-06-11', sort_index=1, name='FRANCIA', route_cost=80, route_agency='DHL', return_to_base_km=10)
            s.add_all([route_a, route_b])
            s.flush()
            s.add_all([
                m.RouteStop(day='2026-06-10', order_no='TP-1', route_id=route_a.id, position=1, route_km=120),
                m.RouteStop(day='2026-06-11', order_no='TP-2', route_id=route_b.id, position=1, route_km=90),
            ])
            s.add_all(
                [
                    m.Order(order_no='TP-1', source='manual', client_name='Cliente 1', address_line='Dir 1', postal_city='28001 - MADRID', ship_date=m.datetime(2026, 6, 10), amount_ht='1.000,00 ?', route_id=route_a.id),
                    m.Order(order_no='TP-2', source='manual', client_name='Cliente 2', address_line='Dir 2', postal_city='28002 - MADRID', ship_date=m.datetime(2026, 6, 11), amount_ht='500,00 ?', route_id=route_b.id),
                ]
            )
            s.commit()
            selected_id = route_b.id

        request = Request({'type': 'http', 'method': 'GET', 'path': '/transport/print', 'query_string': f'selected_route_id={selected_id}'.encode('utf-8'), 'headers': []})
        response = m.transport_print_page(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['rows']), 1)
        self.assertEqual(response.context['rows'][0]['route_name'], 'FRANCIA')
        self.assertEqual(response.context['rows'][0]['amount_show'], f'500,00 {chr(8364)}')
        self.assertEqual(response.context['rows'][0]['kms_show'], '100')
        self.assertEqual(response.context['summary']['routes'], 1)

    def test_transport_page_handles_empty_routes(self):
        request = Request({'type': 'http', 'method': 'GET', 'path': '/transport', 'query_string': b'', 'headers': []})
        response = m.transport_page(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['rows'], [])
        self.assertEqual(response.context['summary']['routes'], 0)
        self.assertEqual(response.context['summary']['amount_show'], f'0,00 {chr(8364)}')
        self.assertEqual(response.context['summary']['cost_show'], f'0,00 {chr(8364)}')

    def test_transport_prices_save_updates_only_valid_amounts(self):
        with Session(m.engine) as s:
            s.add_all([
                m.Order(order_no='PRICE-1', source='manual', client_name='Cliente 1'),
                m.Order(order_no='PRICE-2', source='manual', client_name='Cliente 2'),
            ])
            s.commit()

        response = asyncio.run(m.transport_routes_module.transport_prices_save(_FakeRequest([
            ('price_PRICE-1', '123,45'),
            ('price_PRICE-2', ''),
        ])))

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            self.assertEqual(s.get(m.Order, 'PRICE-1').amount_ht, '123,45 €')
            self.assertIsNone(s.get(m.Order, 'PRICE-2').amount_ht)

    def test_processed_page_renders_status_and_empty_logs(self):
        m.univers_automation_module.configure(
            engine=m.engine,
            Session=m.Session,
            select=m.select,
            Order=m.Order,
            ProcessedLog=m.ProcessedLog,
            UniversOrderSync=m.UniversOrderSync,
            logger=m.logger,
            pdf_inbox=m.PDF_INBOX,
            process_inbox_pdfs=m.queue_import_routes_module.process_inbox_pdfs,
            univers_base_url='http://comunicacion.univers-home.com/',
            univers_username='',
            univers_password='',
            univers_enabled=True,
            univers_start_time='06:30',
            univers_end_time='16:00',
            univers_interval_minutes=30,
        )
        request = Request({'type': 'http', 'method': 'GET', 'path': '/processed', 'query_string': b'', 'headers': []})
        response = m.processed_page(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['title'], 'Procesados')
        self.assertEqual(response.context['logs'], [])
        self.assertFalse(response.context['univers_status']['ready'])

    def test_processed_run_now_without_credentials_creates_error_log(self):
        m.univers_automation_module.configure(
            engine=m.engine,
            Session=m.Session,
            select=m.select,
            Order=m.Order,
            ProcessedLog=m.ProcessedLog,
            UniversOrderSync=m.UniversOrderSync,
            logger=m.logger,
            pdf_inbox=m.PDF_INBOX,
            process_inbox_pdfs=m.queue_import_routes_module.process_inbox_pdfs,
            univers_base_url='http://comunicacion.univers-home.com/',
            univers_username='',
            univers_password='',
            univers_enabled=True,
            univers_start_time='06:30',
            univers_end_time='16:00',
            univers_interval_minutes=30,
        )

        response = m.processed_run_now()

        self.assertEqual(response.status_code, 303)
        self.assertIn('/processed', response.headers['location'])
        self.assertIn('faltan+usuario+y%2Fo+contrase%C3%B1a', response.headers['location'])

        with Session(m.engine) as s:
            logs = s.execute(m.select(m.ProcessedLog).order_by(m.ProcessedLog.id.desc())).scalars().all()
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0].level, 'error')
            self.assertIn('faltan usuario y/o contraseña', logs[0].message.lower())

    def test_univers_last_7_days_filter_accepts_recent_and_rejects_older(self):
        now = datetime(2026, 6, 2, 10, 0)

        self.assertTrue(m.univers_automation_module._is_within_last_days('02-06-2026', now, 7))
        self.assertTrue(m.univers_automation_module._is_within_last_days('27-05-2026', now, 7))
        self.assertFalse(m.univers_automation_module._is_within_last_days('26-05-2026', now, 7))

    def test_univers_idle_logs_keep_first_and_latest_only(self):
        m.univers_automation_module.configure(
            engine=m.engine,
            Session=m.Session,
            select=m.select,
            Order=m.Order,
            ProcessedLog=m.ProcessedLog,
            UniversOrderSync=m.UniversOrderSync,
            logger=m.logger,
            pdf_inbox=m.PDF_INBOX,
            process_inbox_pdfs=m.queue_import_routes_module.process_inbox_pdfs,
            univers_base_url='http://comunicacion.univers-home.com/',
            univers_username='persycom',
            univers_password='secret',
            univers_enabled=True,
            univers_start_time='06:30',
            univers_end_time='16:00',
            univers_interval_minutes=30,
        )

        idle = 'No hay nuevos archivos importados.'
        m.univers_automation_module._store_log('success', 'Importados los pedidos 261602.', datetime(2026, 6, 2, 8, 0), kind='import')
        m.univers_automation_module._store_log('info', idle, datetime(2026, 6, 2, 8, 30), kind='idle')
        m.univers_automation_module._store_log('info', idle, datetime(2026, 6, 2, 9, 0), kind='idle')
        m.univers_automation_module._store_log('info', idle, datetime(2026, 6, 2, 10, 0), kind='idle')
        m.univers_automation_module._store_log('info', idle, datetime(2026, 6, 2, 12, 0), kind='idle')
        m.univers_automation_module._store_log('success', 'Importados los pedidos 261700.', datetime(2026, 6, 2, 12, 30), kind='import')

        with Session(m.engine) as s:
            logs = s.execute(m.select(m.ProcessedLog).order_by(m.ProcessedLog.created_at.asc(), m.ProcessedLog.id.asc())).scalars().all()

        self.assertEqual(len(logs), 4)
        self.assertEqual(logs[0].message, 'Importados los pedidos 261602.')
        self.assertEqual(logs[1].message, idle)
        self.assertEqual(logs[1].created_at.strftime('%H:%M'), '08:30')
        self.assertEqual(logs[2].message, idle)
        self.assertEqual(logs[2].created_at.strftime('%H:%M'), '12:00')
        self.assertEqual(logs[3].message, 'Importados los pedidos 261700.')

    def test_univers_parser_reads_production_planned_departure_with_shifted_columns(self):
        parser = m.univers_automation_module._PedidosTableParser()
        parser.feed("""
            <table>
              <tr>
                <th></th>
                <th></th>
                <th>Referencia</th>
                <th>Nº Pedido</th>
                <th></th>
                <th>Cliente</th>
                <th>Fecha</th>
                <th>Prev. Salida</th>
                <th>Fec. Envío</th>
                <th>Estado</th>
                <th>Documentos</th>
                <th></th>
              </tr>
              <tr>
                <td>&nbsp;</td>
                <td><a href="javascript:void(0);">msg</a></td>
                <td>VEOLIA</td>
                <td>262069</td>
                <td>(10894)</td>
                <td>STORESPACE SARL</td>
                <td>08-07-2026</td>
                <td><a href="javascript:void(0);">upd</a></td>
                <td>27-07-2026</td>
                <td colspan="2"><a href="javascript:void(0);">env</a></td>
                <td>En producción</td>
                <td><a href="/pop/pdf_pedN.php?idi=fr&i=262069&a=2026">FR</a></td>
                <td><a href="/pop/pdf_pedN.php?idi=es&i=262069&a=2026">ES</a></td>
                <td><a href="/pop/xml_pedProvN.php?idi=fr&i=262069&a=2026">XML</a></td>
              </tr>
            </table>
        """)

        self.assertEqual(len(parser.rows), 1)
        self.assertEqual(parser.rows[0].order_no, '262069')
        self.assertEqual(parser.rows[0].planned_departure, '27-07-2026')
        self.assertEqual(parser.rows[0].pdf_href, '/pop/pdf_pedN.php?idi=fr&i=262069&a=2026')

    def test_univers_parser_keeps_production_rows_without_pdf_for_auto_assignment(self):
        parser = m.univers_automation_module._PedidosTableParser()
        parser.feed("""
            <table>
              <tr>
                <th>Referencia</th>
                <th>Nº Pedido</th>
                <th>Cliente</th>
                <th>Fecha</th>
                <th>Prev. Salida</th>
                <th>Fec. Envío</th>
                <th>Estado</th>
                <th>Documentos</th>
              </tr>
              <tr>
                <td>CDE.260214</td>
                <td>261859</td>
                <td>VERISOL OUVERTURES SL</td>
                <td>22-06-2026</td>
                <td>09-07-2026</td>
                <td></td>
                <td>En producción</td>
                <td></td>
              </tr>
            </table>
        """)

        self.assertEqual(len(parser.rows), 1)
        self.assertEqual(parser.rows[0].order_no, '261859')
        self.assertEqual(parser.rows[0].planned_departure, '09-07-2026')
        self.assertEqual(parser.rows[0].pdf_href, '')

    def test_univers_parser_and_sync_read_real_delivery_date(self):
        ua = m.univers_automation_module
        parser = ua._PedidosTableParser()
        parser.feed("""
            <table><tr><th>Referencia</th><th>Nº Pedido</th><th>Cliente</th><th>Fecha</th><th>Prev. Salida</th><th>Fec. Envío</th><th>Estado</th><th>Documentos</th></tr>
            <tr><td>REF</td><td>UV-DEL</td><td>CLIENTE</td><td>20-11-2026</td><td>22-11-2026</td><td>23-11-2026</td><td>Enviado Entreg: 24-11</td><td></td></tr></table>
        """)
        self.assertEqual(parser.rows[0].status_text, 'Enviado Entreg: 24-11')
        with Session(m.engine) as session:
            session.add(m.Order(order_no='UV-DEL', source='pdf', client_name='Cliente'))
            session.commit()
        self.assertEqual(ua._sync_univers_deliveries(parser.rows, datetime(2026, 11, 25)), ['UV-DEL'])
        with Session(m.engine) as session:
            order = session.get(m.Order, 'UV-DEL')
            self.assertEqual(order.delivery_date.date().isoformat(), '2026-11-24')
            self.assertTrue(order.visible_univers)

    def test_univers_sync_assigns_production_orders_and_creates_francia_route(self):
        rows = [
            m.univers_automation_module.UniversPedidoRow(order_no='UV-2', order_date='08-07-2026', pdf_href='/pdf', planned_departure='09-07-2026'),
        ]

        with Session(m.engine) as s:
            s.add_all(
                [
                    m.Order(order_no='UV-1', source='pdf', client_name='Cliente 1', address_line='Dir 1', postal_city='28001 - MADRID'),
                    m.Order(order_no='UV-2', source='pdf', client_name='Cliente 2', address_line='Dir 2', postal_city='28002 - MADRID'),
                    m.Order(order_no='UV-3', source='pdf', client_name='Cliente 3', address_line='Dir 3', postal_city='28003 - MADRID'),
                    m.Order(order_no='MAN-QUEUE', source='manual', client_name='Cliente 4', address_line='Dir 4', postal_city='28004 - MADRID'),
                ]
            )
            s.commit()

        assigned = m.univers_automation_module._sync_pending_univers_orders(['UV-1'], rows)

        self.assertEqual(assigned, ['UV-2'])
        with Session(m.engine) as s:
            uv1 = s.get(m.Order, 'UV-1')
            uv2 = s.get(m.Order, 'UV-2')
            uv3 = s.get(m.Order, 'UV-3')
            manual = s.get(m.Order, 'MAN-QUEUE')
            route = s.get(m.Route, uv2.route_id)
            self.assertFalse(uv1.needs_fechar)
            self.assertIsNone(uv1.ship_date)
            self.assertFalse(uv2.needs_fechar)
            self.assertEqual(uv2.ship_date.date().isoformat(), '2026-07-09')
            self.assertEqual(route.day, '2026-07-09')
            self.assertEqual(route.name, 'FRANCIA')
            self.assertTrue(uv3.needs_fechar)
            self.assertFalse(manual.needs_fechar)

    def test_univers_sync_uses_existing_single_route_for_day(self):
        with Session(m.engine) as s:
            route = m.Route(day='2026-07-10', sort_index=1, name='PORTUGAL')
            s.add(route)
            s.add(m.Order(order_no='UV-SINGLE', source='pdf', client_name='Cliente', address_line='Dir', postal_city='28001 - MADRID'))
            s.commit()
            route_id = route.id

        rows = [
            m.univers_automation_module.UniversPedidoRow(order_no='UV-SINGLE', order_date='09-07-2026', pdf_href='/pdf', planned_departure='10-07-2026'),
        ]
        m.univers_automation_module._sync_pending_univers_orders([], rows)

        with Session(m.engine) as s:
            order = s.get(m.Order, 'UV-SINGLE')
            self.assertEqual(order.route_id, route_id)
            self.assertEqual(order.ship_date.date().isoformat(), '2026-07-10')

    def test_univers_sync_uses_first_fr_route_when_day_has_multiple_routes(self):
        with Session(m.engine) as s:
            route_pt = m.Route(day='2026-07-11', sort_index=1, name='PORTUGAL')
            route_fr = m.Route(day='2026-07-11', sort_index=2, name='FR EXPRESS')
            route_fr_2 = m.Route(day='2026-07-11', sort_index=3, name='FRANCIA 2')
            s.add_all([route_pt, route_fr, route_fr_2])
            s.add(m.Order(order_no='UV-FR', source='pdf', client_name='Cliente', address_line='Dir', postal_city='28001 - MADRID'))
            s.commit()
            route_fr_id = route_fr.id

        rows = [
            m.univers_automation_module.UniversPedidoRow(order_no='UV-FR', order_date='09-07-2026', pdf_href='/pdf', planned_departure='11-07-2026'),
        ]
        m.univers_automation_module._sync_pending_univers_orders([], rows)

        with Session(m.engine) as s:
            order = s.get(m.Order, 'UV-FR')
            self.assertEqual(order.route_id, route_fr_id)
            self.assertEqual(order.ship_date.date().isoformat(), '2026-07-11')

    def test_queue_assign_date_clears_fechar_flag(self):
        with Session(m.engine) as s:
            s.add(
                m.Order(
                    order_no='QF-1',
                    source='pdf',
                    client_name='Cliente fecha',
                    address_line='Dir 1',
                    postal_city='28001 - MADRID',
                    needs_fechar=True,
                )
            )
            s.commit()

        response = m.queue_assign_date(order_no='QF-1', ship_date='2026-06-03')

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as s:
            order = s.get(m.Order, 'QF-1')
            self.assertEqual(order.ship_date.date().isoformat(), '2026-06-03')
            self.assertFalse(order.needs_fechar)

    def test_univers_production_filter_keeps_today_or_future_departures(self):
        now = datetime(2026, 7, 8, 8, 0)
        rows = [
            m.univers_automation_module.UniversPedidoRow(order_no='P-OLD', order_date='01-07-2026', pdf_href='/a', planned_departure='07-07-2026'),
            m.univers_automation_module.UniversPedidoRow(order_no='P-TODAY', order_date='01-07-2026', pdf_href='/b', planned_departure='08-07-2026'),
            m.univers_automation_module.UniversPedidoRow(order_no='P-FUTURE', order_date='01-07-2026', pdf_href='/c', planned_departure='09-07-2026'),
        ]

        kept = [row.order_no for row in rows if m.univers_automation_module._has_planned_departure_today_or_later(row.planned_departure, now)]

        self.assertEqual(kept, ['P-TODAY', 'P-FUTURE'])

    def test_univers_run_cycle_auto_assigns_recent_sent_order_still_pending(self):
        ua = m.univers_automation_module
        originals = {
            'build_opener': ua._build_opener,
            'http_read_text': ua._http_read_text,
            'discover_pedidos_url': ua._discover_pedidos_url,
            'fetch_pedidos_rows': ua._fetch_pedidos_rows,
            'http_read_bytes': ua._http_read_bytes,
            'target_pdf_path': ua._target_pdf_path,
            'process_inbox_pdfs': ua._process_inbox_pdfs,
        }

        with Session(m.engine) as s:
            s.add(m.Order(order_no='SENT-1', source='pdf', client_name='Cliente test', address_line='Dir 1', postal_city='28001 - MADRID'))
            s.commit()

        fetch_calls = []
        def fake_fetch(_opener, _pedidos_url, _referer, status_value):
            fetch_calls.append(status_value)
            if status_value == '3':
                return [
                    ua.UniversPedidoRow(order_no='SENT-1', order_date='01-07-2026', pdf_href='/pdf-enviado', planned_departure='07-07-2026'),
                ]
            return []

        try:
            ua._build_opener = lambda: object()
            ua._http_read_text = lambda _opener, _url, data=None, referer=None: 'ok'
            ua._discover_pedidos_url = lambda _html, _base: 'http://example.test/ped/'
            ua._fetch_pedidos_rows = fake_fetch
            ua._http_read_bytes = lambda _opener, _url, referer=None: b'%PDF-1.4 fake'
            ua._target_pdf_path = lambda order_no: m.PDF_INBOX / f'{order_no}.pdf'
            ua._process_inbox_pdfs = lambda: {'imported_orders': [], 'skipped_orders': [], 'error_files': []}

            result = ua._run_cycle_internal(datetime(2026, 7, 8, 8, 0))
        finally:
            ua._build_opener = originals['build_opener']
            ua._http_read_text = originals['http_read_text']
            ua._discover_pedidos_url = originals['discover_pedidos_url']
            ua._fetch_pedidos_rows = originals['fetch_pedidos_rows']
            ua._http_read_bytes = originals['http_read_bytes']
            ua._target_pdf_path = originals['target_pdf_path']
            ua._process_inbox_pdfs = originals['process_inbox_pdfs']

        self.assertEqual(fetch_calls, ['1', '2', '3'])
        self.assertEqual(result['level'], 'success')
        self.assertIn('Fechados automaticamente: SENT-1.', result['message'])

        with Session(m.engine) as s:
            order = s.get(m.Order, 'SENT-1')
            route = s.get(m.Route, order.route_id)
            self.assertEqual(order.ship_date.date().isoformat(), '2026-07-07')
            self.assertFalse(order.needs_fechar)
            self.assertTrue(order.visible_univers)
            self.assertEqual(route.day, '2026-07-07')
            self.assertEqual(route.name, 'FRANCIA')

    def test_univers_run_cycle_rescues_production_orders_and_auto_assigns_route(self):
        ua = m.univers_automation_module
        originals = {
            'build_opener': ua._build_opener,
            'http_read_text': ua._http_read_text,
            'discover_pedidos_url': ua._discover_pedidos_url,
            'fetch_pedidos_rows': ua._fetch_pedidos_rows,
            'http_read_bytes': ua._http_read_bytes,
            'target_pdf_path': ua._target_pdf_path,
            'process_inbox_pdfs': ua._process_inbox_pdfs,
        }

        def fake_process_inbox():
            with Session(m.engine) as s:
                for order_no in ('RC-1', 'PD-1'):
                    if s.get(m.Order, order_no) is None:
                        s.add(
                            m.Order(
                                order_no=order_no,
                                source='pdf',
                                client_name='Cliente test',
                                address_line='Dir 1',
                                postal_city='28001 - MADRID',
                            )
                        )
                s.commit()
            return {
                'imported_orders': ['RC-1', 'PD-1'],
                'skipped_orders': [],
                'error_files': [],
            }

        fetch_calls = []
        def fake_fetch(_opener, _pedidos_url, _referer, status_value):
            fetch_calls.append(status_value)
            if status_value == '1':
                return [
                    ua.UniversPedidoRow(order_no='RC-1', order_date='08-07-2026', pdf_href='/pdf-recibido', planned_departure=''),
                ]
            if status_value == '2':
                return [
                    ua.UniversPedidoRow(order_no='PD-1', order_date='01-07-2026', pdf_href='/pdf-produccion', planned_departure='09-07-2026'),
                ]
            return []

        try:
            ua._build_opener = lambda: object()
            ua._http_read_text = lambda _opener, _url, data=None, referer=None: 'ok'
            ua._discover_pedidos_url = lambda _html, _base: 'http://example.test/ped/'
            ua._fetch_pedidos_rows = fake_fetch
            ua._http_read_bytes = lambda _opener, _url, referer=None: b'%PDF-1.4 fake'
            ua._target_pdf_path = lambda order_no: m.PDF_INBOX / f'{order_no}.pdf'
            ua._process_inbox_pdfs = fake_process_inbox

            result = ua._run_cycle_internal(datetime(2026, 7, 8, 8, 0))
        finally:
            ua._build_opener = originals['build_opener']
            ua._http_read_text = originals['http_read_text']
            ua._discover_pedidos_url = originals['discover_pedidos_url']
            ua._fetch_pedidos_rows = originals['fetch_pedidos_rows']
            ua._http_read_bytes = originals['http_read_bytes']
            ua._target_pdf_path = originals['target_pdf_path']
            ua._process_inbox_pdfs = originals['process_inbox_pdfs']

        self.assertEqual(fetch_calls, ['1', '2', '3'])
        self.assertEqual(result['level'], 'success')
        self.assertIn('Importados los pedidos RC-1.', result['message'])
        self.assertIn('Rescatados desde En produccion: PD-1.', result['message'])

        with Session(m.engine) as s:
            recibido = s.get(m.Order, 'RC-1')
            produccion = s.get(m.Order, 'PD-1')
            route = s.get(m.Route, produccion.route_id)
            self.assertIsNotNone(recibido)
            self.assertIsNotNone(produccion)
            self.assertFalse(recibido.needs_fechar)
            self.assertTrue(recibido.visible_univers)
            self.assertIsNone(recibido.ship_date)
            self.assertFalse(produccion.needs_fechar)
            self.assertTrue(produccion.visible_univers)
            self.assertEqual(produccion.ship_date.date().isoformat(), '2026-07-09')
            self.assertEqual(route.day, '2026-07-09')
            self.assertEqual(route.name, 'FRANCIA')


    def test_incident_can_be_linked_to_order_and_is_loaded_as_warning(self):
        with Session(m.engine) as session:
            session.add(m.Order(order_no='INC-1', client_name='Cliente incidencia', source='manual'))
            session.commit()

        response = m.incident_routes_module.create_incident(
            order_no='INC-1',
            client='Cliente incidencia',
            concept='Material dañado',
            body='Revisar antes de cargar.',
        )

        self.assertEqual(response.status_code, 303)
        with Session(m.engine) as session:
            order = session.get(m.Order, 'INC-1')
            self.assertEqual(len(order.incidents), 1)
            self.assertEqual(order.incidents[0].concept, 'Material dañado')
            incident_id = order.incidents[0].id

        edited = m.incident_routes_module.edit_incident(
            incident_id,
            order_no='INC-1',
            client='Cliente incidencia',
            concept='Material revisado',
            body='Incidencia actualizada.',
        )
        self.assertEqual(edited.status_code, 303)
        with Session(m.engine) as session:
            self.assertEqual(session.get(m.Incident, incident_id).concept, 'Material revisado')

        deleted = m.incident_routes_module.delete_incident(incident_id)
        self.assertEqual(deleted.status_code, 303)
        with Session(m.engine) as session:
            self.assertIsNone(session.get(m.Incident, incident_id))

    def test_univers_view_only_exposes_current_week_synced_non_verisol_orders_and_marks(self):
        from datetime import date, timedelta

        monday = date.today() - timedelta(days=date.today().weekday())
        with Session(m.engine) as session:
            current_route = m.Route(day=monday.isoformat(), name='UNIVERS', sort_index=1)
            old_route = m.Route(day=(monday - timedelta(days=7)).isoformat(), name='ANTIGUA', sort_index=1)
            session.add_all([current_route, old_route])
            session.flush()
            allowed = m.Order(order_no='UV-OK', reference='REF-1', route_id=current_route.id, client_name='CLIENTE UNIVERS', address_line='Calle Uno', postal_city='28001 Madrid', phone='600000000', info_text='Llamar', amount_ht='SECRETO', visible_univers=True, delivery_date=m.datetime(2026, 11, 5))
            verisol = m.Order(order_no='UV-VERISOL', route_id=current_route.id, client_name='VERISOL', amount_ht='SECRETO', visible_univers=True)
            external = m.Order(order_no='NO-UV', route_id=current_route.id, client_name='OTRO CLIENTE', amount_ht='SECRETO')
            old = m.Order(order_no='UV-OLD', route_id=old_route.id, client_name='CLIENTE UNIVERS', amount_ht='SECRETO')
            hidden = m.Order(order_no='UV-HIDDEN', route_id=current_route.id, client_name='CLIENTE UNIVERS', visible_univers=False)
            session.add_all([allowed, verisol, external, old, hidden])
            session.add_all([
                m.UniversOrderSync(order_no='UV-OK'),
                m.UniversOrderSync(order_no='UV-VERISOL'),
                m.UniversOrderSync(order_no='UV-OLD'),
                m.UniversOrderSync(order_no='UV-HIDDEN'),
                m.Package(order_no='UV-OK', qty=2, length_cm=100, width_cm=20, height_cm=10, package_info='Frágil'),
                m.RouteStop(day=monday.isoformat(), route_id=current_route.id, order_no='UV-OK', position=1, route_day_code='L', route_time='09:30'),
            ])
            session.commit()
            route_id = current_route.id

        request = Request({'type': 'http', 'method': 'GET', 'path': f'/univers/routes/{route_id}', 'query_string': b'', 'headers': []})
        request.state.user = {'username': 'univers-test', 'display_name': 'Univers'}
        response = m.univers_user_routes_module.univers_route(request, route_id)
        rows = response.context['rows']
        self.assertEqual({row['order_no'] for row in rows}, {'UV-OK', 'UV-VERISOL'})
        self.assertNotIn('SECRETO', str(rows))
        self.assertEqual(next(row['order_display'] for row in rows if row['order_no'] == 'UV-OK'), 'UV-OK-REF-1')
        self.assertEqual(next(row['delivery_date'] for row in rows if row['order_no'] == 'UV-OK'), '05/11/2026')
        self.assertEqual(next(row['day'] for row in rows if row['order_no'] == 'UV-OK'), '')
        self.assertEqual(next(row['time'] for row in rows if row['order_no'] == 'UV-OK'), '')
        self.assertEqual(rows[0]['packages'], 2)
        self.assertFalse(rows[0]['marked'])

        toggle = m.univers_user_routes_module.toggle_univers_order(request, route_id, 'UV-OK')
        self.assertEqual(toggle.status_code, 303)
        response = m.univers_user_routes_module.univers_route(request, route_id)
        self.assertTrue(response.context['rows'][0]['marked'])

        home = m.univers_user_routes_module.univers_home(request)
        self.assertEqual([row.name for row in home.context['routes']], ['UNIVERS'])


if __name__ == "__main__":
    unittest.main()












