export interface Connection {
  subscribeMessage<T>(
    callback: (message: T) => void,
    subscribeMessage: { type: string },
  ): Promise<() => Promise<void>>;
}

export interface HomeAssistant {
  connection: Connection;
  callWS<T>(message: { type: string; [key: string]: unknown }): Promise<T>;
  user?: { is_admin: boolean };
}

export interface Layer {
  text: string | null;
  hash: string | null;
}

export type Layers = Record<string, Layer>;

export interface LayerEvent {
  name: string;
  hash: string | null;
}

export interface WsError {
  code: string;
  message: string;
  hash?: string | null;
}

export const LAYER_NAMES = [
  "home.usda",
  "geometry.usda",
  "devices.usda",
  "contents.usda",
  "thermal.usda",
] as const;

export async function getStage(hass: HomeAssistant): Promise<Layers> {
  const { layers } = await hass.callWS<{ layers: Layers }>({
    type: "floormap/stage/get",
  });
  return layers;
}

export async function saveLayer(
  hass: HomeAssistant,
  name: string,
  text: string,
  baseHash: string | null,
): Promise<string> {
  const { hash } = await hass.callWS<{ hash: string }>({
    type: "floormap/layer/save",
    name,
    text,
    base_hash: baseHash,
  });
  return hash;
}

export function subscribeLayers(
  hass: HomeAssistant,
  callback: (event: LayerEvent) => void,
): Promise<() => Promise<void>> {
  return hass.connection.subscribeMessage<LayerEvent>(callback, {
    type: "floormap/subscribe",
  });
}

export function asWsError(error: unknown): WsError {
  if (typeof error === "object" && error !== null && "code" in error) {
    return error as WsError;
  }
  return { code: "unknown", message: String(error) };
}
