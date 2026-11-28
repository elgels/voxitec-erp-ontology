// OntologyGraph.jsx - draws graph.json with React Flow.
// Put graph.json in frontend/public/ so the page can load it from /graph.json.
// Install once in the frontend folder:  npm install @xyflow/react
import { useEffect, useState } from 'react';
import {
  ReactFlow, Background, Controls, MiniMap, Handle, Position, MarkerType,
  useNodesState, useEdgesState,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';

const SIDES = [['top', Position.Top], ['right', Position.Right], ['bottom', Position.Bottom], ['left', Position.Left]];

// One box per object type. Invisible handles on all four sides let each line
// attach to the side graph.json names (sourceHandle / targetHandle).
function ObjectTypeNode({ data }) {
  const planned = data.status === 'planned';
  return (
    <div style={{
      width: 240, padding: 12, borderRadius: 8, background: '#fff',
      border: `1.5px ${planned ? 'dashed' : 'solid'} #94a3b8`, fontSize: 12,
    }}>
      {SIDES.map(([id, pos]) => <Handle key={`s-${id}`} id={`s-${id}`} type="source" position={pos} style={{ opacity: 0 }} />)}
      {SIDES.map(([id, pos]) => <Handle key={`t-${id}`} id={`t-${id}`} type="target" position={pos} style={{ opacity: 0 }} />)}
      <div style={{ fontWeight: 600, fontSize: 14 }}>{data.label}</div>
      <div style={{ color: '#64748b' }}>{data.source ?? 'no dataset yet'} · {data.property_count} properties</div>
      <div style={{ color: '#64748b' }}>key: {data.primary_key} · {data.status}</div>
    </div>
  );
}
const nodeTypes = { objectType: ObjectTypeNode };

export default function OntologyGraph() {
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    fetch(`${import.meta.env.BASE_URL}graph.json`)
      .then((r) => r.json())
      .then((g) => {
        setNodes(g.nodes);
        setEdges(g.edges.map((e) => ({ ...e, markerEnd: { type: MarkerType.ArrowClosed } })));
      });
  }, [setNodes, setEdges]);

  return (
    <div style={{ display: 'flex', height: '100vh' }}>
      <div style={{ flex: 1 }}>
        <ReactFlow
          nodes={nodes} edges={edges} nodeTypes={nodeTypes}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
          onNodeClick={(_, n) => setSelected({ kind: 'node', item: n })}
          onEdgeClick={(_, e) => setSelected({ kind: 'edge', item: e })}
          onPaneClick={() => setSelected(null)}
          fitView
        >
          <Background />
          <Controls />
          <MiniMap />
        </ReactFlow>
      </div>

      {/* Side panel: properties of a clicked object, or evidence of a clicked relationship */}
      {selected && (
        <aside style={{ width: 320, padding: 16, borderLeft: '1px solid #e2e8f0', overflow: 'auto', fontSize: 13 }}>
          {selected.kind === 'node' ? (
            <>
              <h3>{selected.item.data.label}</h3>
              <p>{selected.item.data.description}</p>
              <ul>
                {selected.item.data.properties.map((p) => (
                  <li key={p.name}>{p.name} · {p.type}{p.key ? ` · ${p.key}` : ''}</li>
                ))}
              </ul>
            </>
          ) : (
            <>
              <h3>{selected.item.label}</h3>
              <p>Confidence {Number(selected.item.data.confidence).toFixed(2)} · {selected.item.data.status}</p>
              <p>{selected.item.data.from_key} → {selected.item.data.to_key}</p>
              <p>{selected.item.data.evidence}</p>
            </>
          )}
        </aside>
      )}
    </div>
  );
}
