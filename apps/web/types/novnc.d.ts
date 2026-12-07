/**
 * Minimal type declarations for the untyped `@novnc/novnc` package.
 *
 * The package ships JavaScript only, so the desktop viewer needs these types to
 * satisfy `strict` TypeScript checks during `next build`.
 */
declare module "@novnc/novnc" {
  export interface RFBOptions {
    wsProtocols?: string[];
  }

  export default class RFB extends EventTarget {
    constructor(target: HTMLElement, url: string, options?: RFBOptions);
    scaleViewport: boolean;
    resizeSession: boolean;
    viewOnly: boolean;
    disconnect(): void;
  }
}
