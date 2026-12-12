# Uji backend tanpa database: tanda tangan JWT dan aturan endpoint token embed.

from __future__ import annotations

import base64
import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from api import main


def _dekode(bagian: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(bagian + "=" * (-len(bagian) % 4)))


def test_jwt_hs256_valid_dan_bisa_diverifikasi():
    token = main.tanda_tangan_jwt({"resource": {"dashboard": 2}, "params": {}, "exp": 123}, "rahasia")
    kepala, isi, sig = token.split(".")
    assert _dekode(kepala) == {"alg": "HS256", "typ": "JWT"}
    assert _dekode(isi) == {"resource": {"dashboard": 2}, "params": {}, "exp": 123}
    harap = hmac.new(b"rahasia", f"{kepala}.{isi}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4)) == harap


def test_token_hanya_untuk_item_yang_dipublikasikan(monkeypatch, tmp_path):
    ids = tmp_path / "ids.json"
    ids.write_text(json.dumps({"dashboard": 2, "kartu": {"peta_harga": 56}}))
    monkeypatch.setenv("METABASE_SECRET_KEY", "rahasia")
    monkeypatch.setenv("METABASE_IDS_FILE", str(ids))
    klien = TestClient(main.app)
    cabe = "Cabe Rawit Merah / kg"

    def minta(jenis: str, id_: int, konteks: str | None = cabe):
        return klien.post("/api/metabase-guest-token",
                          json={"entityType": jenis, "entityId": id_, "customContext": konteks})

    ok = minta("dashboard", 2)
    isi = _dekode(ok.json()["jwt"].split(".")[1])
    # komoditas dikunci di token, bukan dipilih lewat widget Metabase
    assert ok.status_code == 200 and isi["resource"] == {"dashboard": 2} and isi["params"] == {"komoditas": [cabe]}
    q = minta("question", 56)
    assert q.status_code == 200 and _dekode(q.json()["jwt"].split(".")[1])["resource"] == {"question": 56}
    assert minta("dashboard", 3).status_code == 403
    assert minta("question", 2).status_code == 403
    # komoditas di luar daftar fokus atau kosong tidak ditandatangani
    assert minta("dashboard", 2, "Emas / gram").status_code == 404
    assert minta("dashboard", 2, None).status_code == 404


def test_token_ditolak_kalau_belum_dikonfigurasi(monkeypatch):
    monkeypatch.delenv("METABASE_SECRET_KEY", raising=False)
    klien = TestClient(main.app)
    assert klien.post("/api/metabase-guest-token", json={"entityType": "dashboard", "entityId": 2}).status_code == 503


def test_komoditas_tidak_dikenal_ditolak():
    assert TestClient(main.app).get("/api/ringkasan", params={"komoditas": "Emas / gram"}).status_code == 404
