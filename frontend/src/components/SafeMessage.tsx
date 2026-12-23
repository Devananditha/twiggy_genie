"use client";

import React from "react";

type CellAlign = "left" | "center" | "right";

/**
 * Strict safe renderer for assistant replies.
 * - Zero raw HTML (never uses dangerouslySetInnerHTML)
 * - Zero remote <img> tags or active links (prevents XSS / beacon exfiltration
 *   from untrusted prompt-injected merchant text).
 * - Supports GitHub-style Markdown pipe tables rendered strictly as React JSX.
 */
function renderInline(line: string, keyPrefix: string): React.ReactNode[] {
  const tokens = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return tokens.map((part, idx) => {
    const key = `${keyPrefix}-${idx}`;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={key} className="font-semibold text-slate-900">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={key}
          className="rounded bg-slate-200/80 px-1 py-0.5 font-mono text-xs text-slate-800"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    // Strip markdown image syntax defensively so remote beacons can never render.
    const sanitized = part.replace(/!\[[^\]]*\]\([^)]*\)/g, "[image omitted]");
    return <React.Fragment key={key}>{sanitized}</React.Fragment>;
  });
}

function splitTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) trimmed = trimmed.slice(0, -1);

  const cells: string[] = [];
  let current = "";
  for (let i = 0; i < trimmed.length; i += 1) {
    const ch = trimmed[i];
    if (ch === "\\" && trimmed[i + 1] === "|") {
      current += "|";
      i += 1;
      continue;
    }
    if (ch === "|") {
      cells.push(current.trim());
      current = "";
      continue;
    }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

function parseSeparatorRow(line: string): CellAlign[] | null {
  if (!line.includes("|")) return null;
  const cells = splitTableRow(line);
  if (cells.length === 0) return null;
  const aligns: CellAlign[] = [];
  for (const cell of cells) {
    if (!/^:?-{3,}:?$/.test(cell)) return null;
    if (cell.startsWith(":") && cell.endsWith(":")) {
      aligns.push("center");
    } else if (cell.endsWith(":")) {
      aligns.push("right");
    } else {
      aligns.push("left");
    }
  }
  return aligns;
}

function alignClass(align: CellAlign | undefined): string {
  if (align === "center") return "text-center";
  if (align === "right") return "text-right";
  return "text-left";
}

export function SafeMessage({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: React.ReactNode[] = [];
  let listItems: string[] = [];

  const flushList = (keyIdx: number) => {
    if (listItems.length === 0) return;
    blocks.push(
      <ul key={`ul-${keyIdx}`} className="my-1.5 list-disc space-y-1 pl-5">
        {listItems.map((item, idx) => (
          <li key={idx}>{renderInline(item, `li-${keyIdx}-${idx}`)}</li>
        ))}
      </ul>
    );
    listItems = [];
  };

  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();

    // Detect GFM pipe table: header row + immediately following separator row.
    if (trimmed.includes("|") && i + 1 < lines.length) {
      const aligns = parseSeparatorRow(lines[i + 1].trim());
      if (aligns) {
        const headers = splitTableRow(trimmed);
        if (headers.length > 0 && headers.length === aligns.length) {
          flushList(i);
          const bodyRows: string[][] = [];
          let j = i + 2;
          while (j < lines.length) {
            const rowTrimmed = lines[j].trim();
            if (!rowTrimmed || !rowTrimmed.includes("|")) break;
            const parsed = splitTableRow(rowTrimmed);
            const normalizedRow = headers.map((_, colIdx) => parsed[colIdx] ?? "");
            bodyRows.push(normalizedRow);
            j += 1;
          }
          blocks.push(
            <div
              key={`tbl-${i}`}
              className="my-2 overflow-x-auto rounded-lg border border-stone-200 bg-white"
            >
              <table className="min-w-full border-collapse text-xs">
                <thead className="bg-stone-100 text-slate-700">
                  <tr>
                    {headers.map((header, colIdx) => (
                      <th
                        key={`th-${i}-${colIdx}`}
                        className={`whitespace-nowrap border-b border-stone-200 px-3 py-2 font-semibold ${alignClass(
                          aligns[colIdx]
                        )}`}
                      >
                        {renderInline(header, `th-${i}-${colIdx}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-stone-100">
                  {bodyRows.map((row, rowIdx) => (
                    <tr
                      key={`tr-${i}-${rowIdx}`}
                      className="even:bg-stone-50/50"
                    >
                      {row.map((cell, colIdx) => (
                        <td
                          key={`td-${i}-${rowIdx}-${colIdx}`}
                          className={`px-3 py-2 align-top text-slate-700 ${alignClass(
                            aligns[colIdx]
                          )}`}
                        >
                          {renderInline(cell, `td-${i}-${rowIdx}-${colIdx}`)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
          i = j - 1;
          continue;
        }
      }
    }

    if (/^[-*•]\s+/.test(trimmed)) {
      listItems.push(trimmed.replace(/^[-*•]\s+/, ""));
      continue;
    }

    flushList(i);
    if (!trimmed) {
      blocks.push(<div key={`sp-${i}`} className="h-1.5" />);
      continue;
    }
    blocks.push(
      <p key={`p-${i}`} className="leading-relaxed">
        {renderInline(trimmed, `p-${i}`)}
      </p>
    );
  }
  flushList(lines.length);

  return <div className="space-y-0.5 text-sm text-slate-800">{blocks}</div>;
}
