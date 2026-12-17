/**
 * 高德地图 JS API 2.0 的最小类型声明。
 * 只声明当前页面实际用到的方法，避免引入 @types/amap-js-api 等额外依赖。
 */

export interface AMapMapInstance {
  add(overlays: unknown | unknown[]): void;
  remove(overlays: unknown | unknown[]): void;
  destroy(): void;
  setFitView(overlays?: unknown[], immediately?: boolean, avoid?: number[]): void;
  setMapStyle(style: string): void;
  setZoomAndCenter(zoom: number, center: [number, number]): void;
}

export interface AMapMarkerInstance {
  on(event: "click", handler: () => void): void;
}

export interface AMapInfoWindowInstance {
  open(map: AMapMapInstance, position: [number, number]): void;
  close(): void;
}

export interface AMapNamespace {
  Map: new (
    container: HTMLElement,
    options: {
      zoom?: number;
      center?: [number, number];
      viewMode?: "2D" | "3D";
      resizeEnable?: boolean;
      mapStyle?: string;
      showLabel?: boolean;
    },
  ) => AMapMapInstance;
  Marker: new (options: {
    position: [number, number];
    title?: string;
    anchor?: string;
    offset?: unknown;
    zIndex?: number;
  }) => AMapMarkerInstance;
  Polyline: new (options: {
    path: [number, number][];
    strokeColor?: string;
    strokeWeight?: number;
    strokeOpacity?: number;
    lineJoin?: string;
    lineCap?: string;
    showDir?: boolean;
    zIndex?: number;
  }) => unknown;
  InfoWindow: new (options: {
    content?: HTMLElement | string;
    offset?: unknown;
    isCustom?: boolean;
  }) => AMapInfoWindowInstance;
}

declare global {
  interface Window {
    AMap?: AMapNamespace;
    _AMapSecurityConfig?: {
      securityJsCode?: string;
    };
  }
}

export {};
