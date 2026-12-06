import datetime as dt
import json

import pytest

import fleet_reminders as fr

TODAY = dt.date(2026, 12, 6)


def veh(reg, mot=None, tax=None, error="", label=""):
    d = lambda s: dt.date.fromisoformat(s) if s else None  # noqa: E731
    return fr.Vehicle(reg=reg, label=label, make="FORD", model="FIESTA", mot_expiry=d(mot), tax_due=d(tax), error=error)


def test_read_fleet_label_driver_and_dedupe(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("Reg,Driver\nab12 cde,Sam\nAB12CDE,dup\n,blank\nTL12OLD,\n", encoding="utf-8")
    assert fr.read_fleet(str(p)) == [("AB12CDE", "Sam"), ("TL12OLD", "")]


def test_read_fleet_needs_reg_column(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("plate\nAB12CDE\n")
    with pytest.raises(ValueError):
        fr.read_fleet(str(p))


def test_digest_window_and_order():
    vs = [veh("A", mot="2027-01-04"), veh("B", mot="2026-12-10", tax="2026-12-01"), veh("C", mot="2027-03-01")]
    d = fr.build_digest(vs, 30, TODAY)
    assert [(i.vehicle.reg, i.kind, i.days) for i in d.items] == [("B", "Tax", -5), ("B", "MOT", 4), ("A", "MOT", 29)]


def test_window_boundary_inclusive():
    d = fr.build_digest([veh("A", mot="2027-01-05")], 30, TODAY)
    assert len(d.items) == 1 and d.items[0].days == 30
    assert fr.build_digest([veh("A", mot="2027-01-06")], 30, TODAY).items == []


def test_errors_collected_not_dropped():
    d = fr.build_digest([veh("ZZ99ZZZ", error="not found")], 30, TODAY)
    assert d.errors and not d.items and not d.empty


def test_missing_dates_ignored():
    assert fr.build_digest([veh("A")], 30, TODAY).empty


@pytest.mark.parametrize("n,text", [(-2, "expired 2 days ago"), (-1, "expired 1 day ago"), (0, "expires today"), (1, "expires tomorrow"), (9, "expires in 9 days")])
def test_when(n, text):
    assert fr.when(n) == text


def test_render_text_and_slack():
    d = fr.build_digest([veh("AB12CDE", mot="2026-12-10", label="Van <1>")], 30, TODAY)
    assert "MOT expires in 4 days" in fr.render_text(d)
    payload = fr.render_slack(d)
    assert "Van &lt;1&gt;" in json.dumps(payload) and "<1>" not in json.dumps(payload)
    assert payload["blocks"][0]["type"] == "header"


def test_fetch_vehicle_maps_fields_and_errors():
    ok = lambda reg, key, base: {"make": "FORD", "model": "KA", "mot": {"expiryDate": "2026-12-10"}, "tax": {"dueDate": None}}  # noqa: E731
    v = fr.fetch_vehicle("AB12CDE", "Van", "k", fetch=ok)
    assert v.mot_expiry == dt.date(2026, 12, 10) and v.tax_due is None

    def bad(reg, key, base):
        raise fr.ApiError(404, "vehicle_not_found")

    assert fr.fetch_vehicle("ZZ99ZZZ", "", "k", fetch=bad).error == "not found"


def test_email_built_and_sent():
    d = fr.build_digest([veh("AB12CDE", mot="2026-12-10")], 30, TODAY)
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent["host"], sent["port"] = host, port

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            sent["tls"] = True

        def login(self, u, p):
            sent["login"] = u

        def send_message(self, m):
            sent["msg"] = m

    env = {"SMTP_HOST": "smtp.example.com", "SMTP_USER": "u", "SMTP_PASSWORD": "p", "EMAIL_TO": "a@x.com, b@x.com", "EMAIL_FROM": "f@x.com"}
    fr.send_email(d, env, smtp_factory=FakeSMTP)
    assert sent["tls"] and sent["port"] == 587 and sent["login"] == "u"
    assert sent["msg"]["To"] == "a@x.com, b@x.com" and "AB12CDE" in sent["msg"].get_content()


def test_slack_rejects_non_https():
    with pytest.raises(ValueError):
        fr.send_slack(fr.build_digest([], 30, TODAY), "http://hooks.example.com/x")


def test_main_requires_key(capsys):
    assert fr.main(["--dry-run"], env={}) == 2
    assert "VARDIC_API_KEY" in capsys.readouterr().err


def test_main_dry_run_offline(monkeypatch, tmp_path, capsys):
    p = tmp_path / "f.csv"
    p.write_text("reg,label\nAB12CDE,Van\n")
    monkeypatch.setattr(fr, "lookup", lambda reg, key, base=fr.API_BASE: {"make": "FORD", "model": "KA", "mot": {"expiryDate": (dt.date.today() + dt.timedelta(days=3)).isoformat()}, "tax": {}})
    monkeypatch.setattr(fr, "fetch_vehicle", lambda reg, label, key, base, fetch=None: fr.Vehicle(reg, label, "FORD", "KA", dt.date.today() + dt.timedelta(days=3)))
    assert fr.main([str(p), "--dry-run"], env={"VARDIC_API_KEY": "k"}) == 0
    assert "MOT expires in 3 days" in capsys.readouterr().out
