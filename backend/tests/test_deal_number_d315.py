"""D-315: два менеджера создают сделки одновременно — оба получают разные номера без повторного ввода."""
import threading

from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401


def test_parallel_deal_creation_distinct_numbers(client):  # noqa: F811
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    barrier = threading.Barrier(6)
    got, errors = [], []

    def worker(email):
        try:
            barrier.wait()
            r = client.post("/api/deals", headers=H(email), json={"client_id": cl["id"], "site": "параллельно"})
            if r.status_code != 201:
                errors.append((r.status_code, r.text[:300]))
            else:
                got.append(r.json()["number"])
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(MGR if i % 2 else CD,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors, errors
    assert len(got) == 6 and len(set(got)) == 6, got
    seqs = sorted(int(n.rsplit("-", 1)[1]) for n in got)
    assert seqs == list(range(seqs[0], seqs[0] + 6)), seqs
