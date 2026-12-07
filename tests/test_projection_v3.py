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
