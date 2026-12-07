import "@testing-library/jest-dom";

// jsdom does not implement HTMLCanvasElement.getContext; return null quietly so PdfPane tests produce clean logs.
if (typeof HTMLCanvasElement !== "undefined") {
  Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
    configurable: true,
    value: () => null,
  });
}
