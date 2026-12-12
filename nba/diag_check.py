import json, sys
raw = open(sys.argv[1]).read()
def bad(c): raise ValueError("non-standard number " + c)
try:
    j = json.loads(raw, parse_constant=bad)
except Exception as e:
    print("JSON error:", e); i = raw.find("NaN"); print("NaN at", i); sys.exit()
ps = j["picks"]; print("picks", len(ps), "keys", sorted(ps[0]) if ps else None, "updatedAt", j.get("updatedAt"))
req = ["id","gameId","tipoffAt","gameStatus","matchup","playerId","playerName","market","side","line","prob","modelProb","marketProb","minOdds","book","odds","ev"]
for k in req:
    n = sum(1 for p in ps if p.get(k) is None)
    if n: print("null", k, n)
print("types", {k: sorted({type(p.get(k)).__name__ for p in ps}) for k in req + ["books","probPush","createdAt","team"]})
