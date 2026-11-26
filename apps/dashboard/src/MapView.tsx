import { PointerEvent, useRef, useState } from "react";
import type { Point, Scenario } from "./types";

// Schematic view of the synthetic topology in local metres. It needs no map tiles,
// so the demonstration works without Internet access.
const VIEW = { x: -40, y: -40, w: 440, h: 300 };

interface Props {
  scenario: Scenario;
  target: Point[] | null;
  selected: string[];
  operational: string[];
  disabled: string[];
  eligible: string[];
  drawing: boolean;
  onDraw?: (polygon: Point[]) => void;
}

const KIND_LABEL: Record<string, string> = { virtual: "virtual", phone: "phone", billboard: "billboard", tv: "TV", radio: "radio" };

export function MapView({ scenario, target, selected, operational, disabled, eligible, drawing, onDraw }: Props) {
  const svg = useRef<SVGSVGElement>(null);
  const [drag, setDrag] = useState<{ start: Point; end: Point } | null>(null);

  // Screen pixels -> scenario metres (the y axis points up in the scenario).
  function toScenario(event: PointerEvent): Point {
    const box = svg.current!.getBoundingClientRect();
    const x = VIEW.x + ((event.clientX - box.left) / box.width) * VIEW.w;
    const y = VIEW.y + VIEW.h - ((event.clientY - box.top) / box.height) * VIEW.h;
    return [Math.round(x / 5) * 5, Math.round(y / 5) * 5];
  }
  const flipY = (y: number) => VIEW.y * 2 + VIEW.h - y;
  const points = (polygon: Point[]) => polygon.map(([x, y]) => `${x},${flipY(y)}`).join(" ");

  function box(a: Point, b: Point): Point[] {
    const [x0, x1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
    const [y0, y1] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]];
  }

  const shown = drag ? box(drag.start, drag.end) : target;
  return (
    <svg ref={svg} className={drawing ? "map drawing" : "map"} viewBox={`${VIEW.x} ${VIEW.y} ${VIEW.w} ${VIEW.h}`}
      role="img" aria-label="Synthetic cell topology"
      onPointerDown={(e) => { if (drawing) { const p = toScenario(e); setDrag({ start: p, end: p }); e.currentTarget.setPointerCapture(e.pointerId); } }}
      onPointerMove={(e) => { if (drag) setDrag({ start: drag.start, end: toScenario(e) }); }}
      onPointerUp={() => {
        if (drag && drag.start[0] !== drag.end[0] && drag.start[1] !== drag.end[1]) onDraw?.(box(drag.start, drag.end));
        setDrag(null);
      }}>
      {scenario.cells.map((cell) => {
        const state = disabled.includes(cell.id) ? "outage"
          : operational.includes(cell.id) ? "operational"
          : selected.includes(cell.id) ? "outage" : "idle";
        const xs = cell.polygon.map((p) => p[0]), ys = cell.polygon.map((p) => p[1]);
        return (
          <g key={cell.id}>
            <polygon className={`cell ${state}`} points={points(cell.polygon)} />
            <text className="cell-label" x={Math.min(...xs) + 4} y={flipY(Math.max(...ys)) + 12}>
              {cell.id}{state === "outage" ? " (outage)" : ""}
            </text>
          </g>
        );
      })}
      {shown && <polygon className="target" points={points(shown)} />}
      {scenario.receivers.filter((r) => r.position).map((r) => (
        <g key={r.id} className={eligible.includes(r.id) ? "receiver hit" : "receiver"}>
          {r.kind === "virtual"
            ? <circle cx={r.position![0]} cy={flipY(r.position![1])} r={3.2} />
            : <rect x={r.position![0] - 3.5} y={flipY(r.position![1]) - 3.5} width={7} height={7} />}
          <title>{`${r.id} (${KIND_LABEL[r.kind]}) served by ${r.cell_id}`}</title>
          {r.kind !== "virtual" && <text x={r.position![0] + 6} y={flipY(r.position![1]) + 3}>{KIND_LABEL[r.kind]}</text>}
        </g>
      ))}
    </svg>
  );
}
