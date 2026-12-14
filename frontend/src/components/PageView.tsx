import { useRef, useState, type PointerEvent } from "react";
import type { PageSize, Rect, Redaction } from "../api";

export interface Selection {
  id: string;
  rectIndex: number;
}

interface Props {
  page: number; // 1-based
  size: PageSize;
  imageUrl: string;
  redactions: Redaction[]; // only the ones on this page
  selected: Selection | null;
  onSelect: (selection: Selection | null) => void;
  onCreate: (rect: Rect) => void;
  onChangeRect: (id: string, rectIndex: number, rect: Rect) => void;
}

type Corner = "nw" | "ne" | "sw" | "se";

// What the pointer is doing right now. The rect is only committed on pointer up.
type Drag =
  | { kind: "draw"; start: [number, number]; rect: Rect }
  | { kind: "move"; id: string; rectIndex: number; start: [number, number]; original: Rect; rect: Rect }
  | { kind: "resize"; id: string; rectIndex: number; corner: Corner; original: Rect; rect: Rect };

const MIN_SIZE = 3; // points; smaller drawn boxes are treated as a click
const HANDLE = 4; // half the handle size, in points

const normalize = ([x0, y0, x1, y1]: Rect): Rect => [
  Math.min(x0, x1),
  Math.min(y0, y1),
  Math.max(x0, x1),
  Math.max(y0, y1),
];

/** One PDF page as an image, with redaction boxes drawn on top in PDF coordinates. */
export default function PageView({ page, size, imageUrl, redactions, selected, onSelect, onCreate, onChangeRect }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);

  // Converts a pointer position to PDF points on this page.
  const toPoint = (e: PointerEvent): [number, number] => {
    const box = svgRef.current!.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * size.width;
    const y = ((e.clientY - box.top) / box.height) * size.height;
    return [Math.max(0, Math.min(size.width, x)), Math.max(0, Math.min(size.height, y))];
  };

  const begin = (e: PointerEvent, next: Drag) => {
    if (e.button !== 0) return;
    e.stopPropagation();
    svgRef.current!.setPointerCapture(e.pointerId);
    setDrag(next);
  };

  const onBackgroundDown = (e: PointerEvent) => {
    const p = toPoint(e);
    onSelect(null);
    begin(e, { kind: "draw", start: p, rect: [p[0], p[1], p[0], p[1]] });
  };

  const onBoxDown = (e: PointerEvent, id: string, rectIndex: number, rect: Rect) => {
    onSelect({ id, rectIndex });
    begin(e, { kind: "move", id, rectIndex, start: toPoint(e), original: rect, rect });
  };

  const onHandleDown = (e: PointerEvent, id: string, rectIndex: number, rect: Rect, corner: Corner) =>
    begin(e, { kind: "resize", id, rectIndex, corner, original: rect, rect });

  const onPointerMove = (e: PointerEvent) => {
    if (!drag) return;
    const [x, y] = toPoint(e);
    if (drag.kind === "draw") {
      setDrag({ ...drag, rect: [drag.start[0], drag.start[1], x, y] });
    } else if (drag.kind === "move") {
      const [x0, y0, x1, y1] = drag.original;
      // Keep the box inside the page.
      const dx = Math.max(-x0, Math.min(size.width - x1, x - drag.start[0]));
      const dy = Math.max(-y0, Math.min(size.height - y1, y - drag.start[1]));
      setDrag({ ...drag, rect: [x0 + dx, y0 + dy, x1 + dx, y1 + dy] });
    } else {
      const [x0, y0, x1, y1] = drag.original;
      const c = drag.corner;
      setDrag({ ...drag, rect: [c.includes("w") ? x : x0, c.includes("n") ? y : y0, c.includes("e") ? x : x1, c.includes("s") ? y : y1] });
    }
  };

  const onPointerUp = () => {
    if (!drag) return;
    const rect = normalize(drag.rect);
    const big = rect[2] - rect[0] >= MIN_SIZE && rect[3] - rect[1] >= MIN_SIZE;
    if (drag.kind === "draw") {
      if (big) onCreate(rect);
    } else if (big && rect.some((v, i) => Math.abs(v - drag.original[i]) > 0.01)) {
      onChangeRect(drag.id, drag.rectIndex, rect);
    }
    setDrag(null);
  };

  const boxes = redactions.flatMap((r) =>
    r.rects.map((rect, rectIndex) => {
      const live = drag && drag.kind !== "draw" && drag.id === r.id && drag.rectIndex === rectIndex ? normalize(drag.rect) : rect;
      return { r, rectIndex, rect: live };
    }),
  );
  const draft = drag?.kind === "draw" ? normalize(drag.rect) : null;

  return (
    <div className="page" data-page={page} style={{ aspectRatio: `${size.width} / ${size.height}` }}>
      <img src={imageUrl} alt={`Page ${page}`} loading="lazy" draggable={false} />
      <svg
        ref={svgRef}
        viewBox={`0 0 ${size.width} ${size.height}`}
        onPointerDown={onBackgroundDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => setDrag(null)}
      >
        {boxes.map(({ r, rectIndex, rect }) => {
          const isSelected = selected?.id === r.id;
          const [x0, y0, x1, y1] = rect;
          return (
            <g key={`${r.id}-${rectIndex}`}>
              <rect
                className={`box box-${r.status}${isSelected ? " box-selected" : ""}`}
                x={x0}
                y={y0}
                width={x1 - x0}
                height={y1 - y0}
                onPointerDown={(e) => onBoxDown(e, r.id, rectIndex, r.rects[rectIndex])}
              />
              {isSelected && selected?.rectIndex === rectIndex &&
                (["nw", "ne", "sw", "se"] as Corner[]).map((corner) => (
                  <rect
                    key={corner}
                    className="handle"
                    x={(corner.includes("w") ? x0 : x1) - HANDLE}
                    y={(corner.includes("n") ? y0 : y1) - HANDLE}
                    width={HANDLE * 2}
                    height={HANDLE * 2}
                    style={{ cursor: corner === "nw" || corner === "se" ? "nwse-resize" : "nesw-resize" }}
                    onPointerDown={(e) => onHandleDown(e, r.id, rectIndex, r.rects[rectIndex], corner)}
                  />
                ))}
            </g>
          );
        })}
        {draft && <rect className="box box-draft" x={draft[0]} y={draft[1]} width={draft[2] - draft[0]} height={draft[3] - draft[1]} />}
      </svg>
      <span className="page-number">Page {page}</span>
    </div>
  );
}
