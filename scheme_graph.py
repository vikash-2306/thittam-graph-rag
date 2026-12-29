"""Bounded, read-only, one-hop graph projections for individual answer sources."""
import json
from pathlib import Path
from functools import lru_cache

ASSETS = Path(__file__).parent / "ui_assets"
TYPES = {"OFFERS": "Department", "BENEFITS": "Beneficiary", "HAS_FUNDING": "Funding",
         "HAS_ELIGIBILITY": "Eligibility", "SPONSORED_BY": "Sponsor", "PROVIDES": "Benefit",
         "PREFERENCE_FOR": "Beneficiary", "ELIGIBLE_GROUP": "Beneficiary", "AVAILABLE_IN": "District"}
COLORS = {"Scheme": "#104f40", "Department": "#668971", "Beneficiary": "#c5892e",
          "Funding": "#50789c", "Eligibility": "#885d41", "District": "#568685",
          "Benefit": "#75698a", "Sponsor": "#717c66"}
LIMIT = 12
QUERY = """
MATCH (s:TNSchemeKG:Scheme {id: $id})-[r]-(n:TNSchemeKG)
WHERE type(r) IN $types AND n.name IS NOT NULL AND n.id IS NOT NULL
RETURN DISTINCT s.name AS scheme, type(r) AS rel, startNode(r) = s AS outgoing,
       n.id AS id, n.name AS name, labels(n) AS labels
ORDER BY CASE WHEN rel = 'AVAILABLE_IN' THEN 1 ELSE 0 END, rel, name
LIMIT $limit
"""


def fetch(driver, sid):
    from neo4j import Query
    with driver.session(default_access_mode="READ") as session:
        records = [r.data() for r in session.run(
            Query(QUERY, timeout=5), id=sid, types=list(TYPES), limit=LIMIT + 1)]
    nodes, edges = {}, []
    for r in records[:LIMIT]:
        kind = TYPES.get(r["rel"])
        if kind not in r["labels"] or not r["scheme"] or r["id"] == sid:
            continue
        for key, label, name in ((sid, "Scheme", r["scheme"]), (r["id"], kind, r["name"])):
            if key not in nodes:
                nodes[key] = dict(id=str(len(nodes)), kind=label, name=str(name)[:1500], color=COLORS[label])
        a, b = nodes[sid]["id"], nodes[r["id"]]["id"]
        if not r["outgoing"]:
            a, b = b, a
        edges.append(dict(source=a, target=b, label=r["rel"]))
    return dict(nodes=list(nodes.values()), edges=edges, limited=len(records) > LIMIT)


@lru_cache(maxsize=1)
def library():
    return (ASSETS / "cytoscape.min.js").read_text(encoding="utf8")


def document(graph):
    payload = json.dumps(graph, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
    return """<!doctype html><meta charset=utf-8><style>
    *{box-sizing:border-box} body{margin:0;color:#21453a;font:13px system-ui;background:#fffefa}
    #map{height:365px;border:1px solid #dae2d9;border-radius:12px;background:#f7f8f1}
    #tools{position:absolute;right:9px;top:9px;display:flex;gap:4px}
    button,select{border:1px solid #c5d5c8;background:#fffefa;color:#104f40;border-radius:7px;
    padding:6px 9px;cursor:pointer;max-width:100%;font:inherit}
    button:focus-visible,select:focus-visible{outline:2px solid #995326}
    #info{margin:6px 0;line-height:1.5;overflow-wrap:anywhere;max-height:60px;overflow:auto}
    select{margin-top:8px;width:100%}
    </style><div id="map" role="img" aria-label="Scheme relationships"></div>
    <div id="tools"><button aria-label="Zoom out">−</button><button aria-label="Zoom in">+</button>
    <button>Fit</button></div><select aria-label="Inspect node or relationship"></select>
    <div id="info" aria-live="polite" tabindex="0">Drag nodes to arrange them. Select a connection to inspect it.</div>
    <script>""" + library() + """</script><script>
    const g=""" + payload + """, map=document.querySelector('#map'),info=document.querySelector('#info'),
    picker=document.querySelector('select'), short=s=>s.length>24?s.slice(0,23)+'…':s;
    const cy=cytoscape({container:map, minZoom:.15,maxZoom:3,wheelSensitivity:.22,
      elements:[...g.nodes.map(d=>({data:{...d,title:short(d.name)}})),...g.edges.map(data=>({data}))],
      layout:{name:'preset'},style:[
      {selector:'node',style:{'background-color':'data(color)',label:'data(title)',width:26,height:26,
       'font-size':12,'font-family':'system-ui',color:'#173e31','text-valign':'bottom','text-margin-y':5,
       'text-wrap':'wrap','text-max-width':115,'text-background-color':'#f7f8f1','text-background-opacity':.94}},
      {selector:'node[kind="Scheme"]',style:{width:38,height:38,'font-weight':'bold'}},
      {selector:'edge',style:{label:'data(label)','font-size':10,'text-rotation':'autorotate',
       'text-background-color':'#f7f8f1','text-background-opacity':1,'text-background-padding':3,
       'curve-style':'bezier','line-color':'#94ac9e','target-arrow-color':'#678878',
       'target-arrow-shape':'triangle',width:1.6,color:'#355548'}}]});
    const count=g.nodes.length-1;
    cy.nodes().forEach((n,i)=>{
      const a=2*Math.PI*(i-1)/count+.22;
      n.position(i?{x:230*Math.cos(a),y:189*Math.sin(a)}:{x:0,y:0});
    });
    const fit=()=>cy.fit(cy.elements(),18);
    new ResizeObserver(()=>{cy.resize();fit()}).observe(map);fit();
    const buttons=document.querySelectorAll('button');
    buttons.forEach((b,i)=>b.onclick=()=>i===2?fit():cy.zoom({level:cy.zoom()*(i?1.3:.77),
      renderedPosition:{x:cy.width()/2,y:cy.height()/2}}));
    const describe=n=>n.data('kind')+' · '+n.data('name');
    const details=e=>e.isNode()?describe(e):describe(e.source())+' → '+e.data('label')+' → '+describe(e.target());
    cy.on('mouseover tap','node,edge',e=>info.textContent=details(e.target));
    picker.add(new Option('Inspect a connection…',''));
    cy.edges().forEach((e,i)=>picker.add(new Option(e.data('label')+' · '+short(
      (e.source().id()==='0'?e.target():e.source()).data('name')),i)));
    picker.onchange=()=>{if(picker.value!==''){const e=cy.edges()[+picker.value];info.textContent=details(e);cy.fit(e.connectedNodes(),35)}};
    </script>"""
