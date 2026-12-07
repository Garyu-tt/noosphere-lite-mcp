from types import SimpleNamespace
import pytest
from noosphere_lite.projection_v3 import project
from noosphere_lite.vault import VaultError

def test_projection_privacy_and_bounds():
    def node(i,kind="note",**extra):
        return dict(id=i,title=i,body="private text",kind=kind,status="current",**extra)
    nodes={"a":node("a"),"b":dict(node("b"),status="stale"),"c":node("c",archived=True),
           "d":node("d","evidence_claim"),"e":node("e","git_anchor")}
    state=SimpleNamespace(nodes=nodes,links={("a","b","derived_from"):None,("a","c","related"):None,("a","d","related"):None},seq=8)
    vault=SimpleNamespace(_snapshot=lambda:state)
    out=project(vault)
    assert out["revision"]==8 and not out["truth_guaranteed"]
    assert [n["id"] for n in out["nodes"]]==["a","b"]
    assert all("body" not in n for n in out["nodes"])
    assert out["links"]==[{"source":"a","target":"b","relation":"derived_from"}]
    assert project(vault,limit=1)["truncated"]
    assert not project(vault,include_stale=False)["links"]
    assert [n["id"] for n in project(vault,query="b")["nodes"]]==["b"]
    with pytest.raises(VaultError):project(vault,limit=True)
    with pytest.raises(VaultError):project(vault,limit=10001)

def test_activation():
    from noosphere_lite.association_v3 import activate
    nodes={i:dict(id=i,title=i,kind="note",status="stale" if i=="d" else "current") for i in "abcd"}
    state=SimpleNamespace(nodes=nodes,links={("a","b","supports"):None,("b","c","related"):None,("a","d","supports"):None},seq=4)
    vault=SimpleNamespace(_snapshot=lambda:state)
    result=activate(vault,"a")
    assert [m["id"] for m in result["matches"]]==["a","b","c"]
    assert result["matches"][2]["activation"]==0.44
    assert len(activate(vault,"a",depth=0)["matches"])==1
    with pytest.raises(VaultError):activate(vault,"d")


def test_focus_outside_projection():
    from noosphere_lite.association_v3 import activate,focus
    nodes={f"a{i:05}":dict(id=f"a{i:05}",title="irrelevant",kind="note",status="current") for i in range(10001)}
    for i in ("z-seed","z-target"):
        nodes[i]=dict(id=i,title=i,kind="note",status="current",body="private")
    state=SimpleNamespace(nodes=nodes,links={("z-seed","z-target","supports"):None},seq=99)
    vault=SimpleNamespace(_snapshot=lambda:state)
    assert "z-seed" not in {n["id"] for n in project(vault,limit=10000)["nodes"]}
    out=focus(vault,"z-seed")
    assert out["revision"]==99 and out["recall"]["matches"][1]["activation"]==.8
    assert len(out["nodes"])==2 and all("body" not in n for n in out["nodes"])
    assert out["recall"]["matches"][1]["path"]==[{"from":"z-seed","to":"z-target","relation":"supports","reverse":False}]

def test_focus_hop_budget_and_stale():
    from noosphere_lite.association_v3 import activate
    nodes={i:dict(id=i,title=i,kind="note",status="current") for i in "abcde"}
    nodes["e"]["status"]="stale"
    links={("a","b","related"):None,("a","c","supports"):None,("c","b","supports"):None,
           ("b","d","supports"):None,("b","e","supports"):None}
    state=SimpleNamespace(nodes=nodes,links=links,seq=1)
    vault=SimpleNamespace(_snapshot=lambda:state)
    hits={m["id"]:m for m in activate(vault,"a",depth=2)["matches"]}
    assert hits["b"]["activation"]==.64 and hits["d"]["activation"]==.44
    assert "e" not in hits and len(hits["d"]["path"])==2

def test_recall_transition_budget(monkeypatch):
    from noosphere_lite import association_v3 as a
    nodes={i:dict(id=i,title=i,kind="note",status="current") for i in "abc"}
    state=SimpleNamespace(nodes=nodes,links={("a","b","supports"):None,("b","c","related"):None},seq=1)
    monkeypatch.setattr(a,"MAX_TRANSITIONS",1)
    out=a.activate(SimpleNamespace(_snapshot=lambda:state),"a")
    assert out["partial"] and out["transitions"]==1
