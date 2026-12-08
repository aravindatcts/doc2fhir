import { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import type { PdfHighlight } from "../lib/highlighting";
import type { PageTextIndex } from "../lib/search";
import { apiAuthorization } from "../shared/api/http";
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from "../shared/ui/Icons";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfPaneProps {
  pdfUrl: string | null;
  token?: string | null;
  pageNumber: number;
  pageCount: number;
  highlights: PdfHighlight[];
  badgeText?: string | null;
  onPageChange: (page: number) => void;
  onPageCountLoaded?: (count: number) => void;
  onPdfTextIndexed?: (pages: PageTextIndex[]) => void;
  onHighlightClick?: (findingId: string) => void;
}

export function PdfPane({
  pdfUrl,
  token,
  pageNumber,
  pageCount,
  highlights,
  badgeText,
  onPageChange,
  onPageCountLoaded,
  onPdfTextIndexed,
  onHighlightClick,
}: PdfPaneProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const onPageCountLoadedRef = useRef(onPageCountLoaded);
  const onPdfTextIndexedRef = useRef(onPdfTextIndexed);
  onPageCountLoadedRef.current = onPageCountLoaded;
  onPdfTextIndexedRef.current = onPdfTextIndexed;
  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [zoom, setZoom] = useState<number>(1.15);
  const [canvasSize, setCanvasSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  const [renderError, setRenderError] = useState<string | null>(null);

  // Load PDF document and index text items for full-text search.
  useEffect(() => {
    if (!pdfUrl) {
      setPdfDoc(null);
      return;
    }
    let cancelled = false;
    let loadedDoc: pdfjsLib.PDFDocumentProxy | null = null;
    setRenderError(null);
    const httpHeaders = apiAuthorization(pdfUrl, token);
    const loadingTask = pdfjsLib.getDocument(httpHeaders.Authorization ? { url: pdfUrl, httpHeaders } : pdfUrl);

    loadingTask.promise
      .then(async (doc) => {
        if (cancelled) {
          await doc.destroy();
          return;
        }
        loadedDoc = doc;
        setPdfDoc(doc);
        onPageCountLoadedRef.current?.(doc.numPages);

        // Extract normalized text boxes per page for bidirectional PDF search.
        const indexed: PageTextIndex[] = [];
        for (let p = 1; p <= doc.numPages; p += 1) {
          const page = await doc.getPage(p);
          const vp = page.getViewport({ scale: 1 });
          const textContent = await page.getTextContent();
          const items: PageTextIndex["items"] = [];
          for (const raw of textContent.items) {
            if (!("str" in raw) || !raw.str.trim()) continue;
            const tx = Array.isArray(raw.transform) ? raw.transform : [];
            const x = typeof tx[4] === "number" ? tx[4] : 0;
            const y = typeof tx[5] === "number" ? tx[5] : 0;
            const w = Math.max(raw.width || 1, 1);
            const h = Math.max(Math.abs(typeof tx[3] === "number" ? tx[3] : (raw.height ?? 10)), 8);
            const x0 = Math.max(0, Math.min(1, x / vp.width));
            const y0 = Math.max(0, Math.min(1, (vp.height - (y + h)) / vp.height));
            const x1 = Math.max(x0, Math.min(1, (x + w) / vp.width));
            const y1 = Math.max(y0, Math.min(1, (vp.height - y) / vp.height));
            items.push({ str: raw.str, x0, y0, x1, y1 });
          }
          indexed.push({
            page: p,
            fullText: items.map((i) => i.str).join(" "),
            items,
          });
        }
        if (!cancelled) {
          onPdfTextIndexedRef.current?.(indexed);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setRenderError(err instanceof Error ? err.message : "Failed to load PDF");
        }
      });

    return () => {
      cancelled = true;
      void loadedDoc?.destroy();
      void loadingTask.destroy();
    };
  }, [pdfUrl, token]);

  // Render active page to canvas.
  useEffect(() => {
    if (!pdfDoc || !canvasRef.current) return;
    const clampedPage = Math.max(1, Math.min(pageNumber, pdfDoc.numPages));
    let cancelled = false;
    let renderTask: pdfjsLib.RenderTask | null = null;

    pdfDoc
      .getPage(clampedPage)
      .then((page) => {
        if (cancelled || !canvasRef.current) return;
        const viewport = page.getViewport({ scale: zoom });
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        setCanvasSize({ width: canvas.width, height: canvas.height });
        renderTask = page.render({ canvasContext: ctx, viewport });
        return renderTask.promise;
      })
      .catch((err: unknown) => {
        if (!cancelled && err instanceof Error && err.name !== "RenderingCancelledException") {
          setRenderError(err.message);
        }
      });

    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [pdfDoc, pageNumber, zoom]);

  const pageHighlights = highlights.filter((h) => h.page === pageNumber);
  const totalPages = pdfDoc?.numPages ?? pageCount;

  return (
    <section className="pane pdf-pane" aria-label="Source PDF viewer">
      <div className="pdf-header-bar">
        <div className="pdf-header-left">
          <h2 className="pane-heading">Source PDF</h2>
          {badgeText && (
            <span className="pdf-context-pill" data-testid="pdf-context-badge">
              {badgeText}
            </span>
          )}
        </div>
        <div className="pdf-controls">
          <div className="pill-control-group">
            <button
              type="button"
              className="pill-ctrl-btn"
              aria-label="Previous page"
              disabled={pageNumber <= 1}
              onClick={() => onPageChange(Math.max(1, pageNumber - 1))}
            >
              <ChevronLeftIcon />
            </button>
            <span className="page-indicator">
              Page {pageNumber} / {Math.max(1, totalPages)}
            </span>
            <button
              type="button"
              className="pill-ctrl-btn"
              aria-label="Next page"
              disabled={pageNumber >= totalPages}
              onClick={() => onPageChange(Math.min(totalPages, pageNumber + 1))}
            >
              <ChevronRightIcon />
            </button>
          </div>
          <div className="pill-control-group">
            <button
              type="button"
              className="pill-ctrl-btn"
              aria-label="Zoom out"
              onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.15).toFixed(2)))}
            >
              <ZoomOutIcon />
            </button>
            <span className="zoom-indicator">{Math.round(zoom * 100)}%</span>
            <button
              type="button"
              className="pill-ctrl-btn"
              aria-label="Zoom in"
              onClick={() => setZoom((z) => Math.min(2.5, +(z + 0.15).toFixed(2)))}
            >
              <ZoomInIcon />
            </button>
          </div>
        </div>
      </div>

      <div className="pdf-scroll">
        {!pdfUrl ? (
          <div className="empty-state">Upload a clinical PDF to view it side-by-side.</div>
        ) : renderError ? (
          <div className="error-banner">{renderError}</div>
        ) : (
          <div
            className="pdf-canvas-wrapper"
            style={{
              width: canvasSize.width || undefined,
              height: canvasSize.height || undefined,
            }}
          >
            <canvas ref={canvasRef} className="pdf-canvas" />
            <div className="pdf-overlay" data-testid="pdf-highlight-overlay">
              {pageHighlights.map((h, idx) => (
                <div
                  key={`${h.kind}-${h.page}-${idx}`}
                  data-testid={`pdf-highlight-${h.kind}`}
                  className={`pdf-highlight pdf-highlight-${h.kind}`}
                  role={h.findingId ? "button" : undefined}
                  tabIndex={h.findingId ? 0 : undefined}
                  aria-label={h.findingId ? `Select highlighted finding on page ${h.page}` : undefined}
                  style={{
                    left: `${h.x0 * 100}%`,
                    top: `${h.y0 * 100}%`,
                    width: `${Math.max(0.4, (h.x1 - h.x0) * 100)}%`,
                    height: `${Math.max(0.4, (h.y1 - h.y0) * 100)}%`,
                  }}
                  onClick={() => {
                    if (h.findingId) onHighlightClick?.(h.findingId);
                  }}
                  onKeyDown={(e) => {
                    if (h.findingId && (e.key === "Enter" || e.key === " ")) {
                      e.preventDefault();
                      onHighlightClick?.(h.findingId);
                    }
                  }}
                />
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
