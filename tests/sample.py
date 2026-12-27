"""Synthetic V7 fixture. No account information or player data."""
import json


def sample(folder):
    folder.mkdir()
    g = dict(filename="Globals.tscn", money=12345, max_money_seen=12345,
             passive_income=0, num_packs_opened=0, num_ads_seen=-1, mercy_timer=1,
             mythic_mercy_timer=2, painted_mythic_mercy_timer=3, rainbow_mercy_timer=4)
    rows = [g, {"Betta": [-1, 0]}, {}, {}, {}, {}]
    (folder / "globals.save").write_bytes(b"\xef\xbb\xbf" +
        "\r\n".join(map(json.dumps, rows)).encode())
    for n in range(8):
        rows = [dict(filename="Tank.tscn", max_num_fishes=20, water_type=int(n > 3),
                     lamp_energy=1.0, pebbles="Ocean Floor", lamp_color="ffffffff")]
        if n <= 3:
            rows += [dict(filename="res://Fish/Betta.tscn", color=0, level=1,
                          nickname=name, xp=0, rarity=0) for name in "ABC"]
        (folder / f"tank_{n}_objects.save").write_bytes(
            "".join(json.dumps(r) + "\n" for r in rows).encode())
    return folder
