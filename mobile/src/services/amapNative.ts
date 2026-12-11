import { NativeModules, Platform } from "react-native";

export type AmapSdkKeys = {
  androidKey?: string;
  iosKey?: string;
};

export type AmapInitStatus =
  | "uninitialized"
  | "declined"
  | "initialized_native"
  | "fallback_expo_location"
  | "error";

export type AmapSdkState = {
  status: AmapInitStatus;
  consentGranted: boolean;
  nativeAvailable: boolean;
  engineLabel: string;
  hint: string;
  lastError?: string;
};

export type Coordinate = {
  latitude: number;
  longitude: number;
};

export type LandmarkCoordSource = {
  id: number;
  name: string;
  work_title: string;
  ip_type: string;
  city_name?: string | null;
  normalized_address: string;
  description: string;
  latitude?: number | null;
  longitude?: number | null;
  country_code?: string | null;
  gcj02_latitude?: number | null;
  gcj02_longitude?: number | null;
};

export type LandmarkWithDistance<T extends LandmarkCoordSource = LandmarkCoordSource> = T & {
  distanceMeters: number | null;
  coord: Coordinate | null;
};

/**
 * expo-gaode-map 可选原生模块接口定义。
 * 在未执行 `npm install expo-gaode-map` 与 `expo prebuild` 时保持纯 TS 类型安全。
 */
export type ExpoGaodeMapModule = {
  MapView?: React.ComponentType<Record<string, unknown>>;
  Marker?: React.ComponentType<Record<string, unknown>>;
  init?: (config: { androidKey?: string; iosKey?: string }) => void | Promise<void>;
  updatePrivacyShow?: (hasShow: boolean, hasContainsPrivacy: boolean) => void;
  updatePrivacyAgree?: (hasAgree: boolean) => void;
  addGeofence?: (params: {
    id: string;
    latitude: number;
    longitude: number;
    radius: number;
  }) => Promise<void>;
  removeAllGeofences?: () => Promise<void>;
  onGeofenceEvent?: (cb: (event: { customId?: string; status?: string }) => void) => {
    remove: () => void;
  };
};

let currentState: AmapSdkState = {
  status: "uninitialized",
  consentGranted: false,
  nativeAvailable: false,
  engineLabel: "未初始化",
  hint: "等待隐私授权确认",
};

let cachedNativeModule: ExpoGaodeMapModule | null | undefined = undefined;

/**
 * 运行时安全探测 `expo-gaode-map` 原生模块是否已打入当前客户端。
 * 使用动态包名与 NativeModules 探测，避免在未安装该包时阻断本地 `tsc --noEmit`。
 */
export function getExpoGaodeMapModule(): ExpoGaodeMapModule | null {
  if (cachedNativeModule !== undefined) {
    return cachedNativeModule;
  }

  const hasNativeBridge = Boolean(
    NativeModules?.ExpoGaodeMap ||
      NativeModules?.ExpoGaodeMapView ||
      NativeModules?.AMapGeofence
  );

  if (!hasNativeBridge) {
    cachedNativeModule = null;
    return null;
  }

  try {
    const pkgName = "expo-gaode-map";
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const dynamicRequire = Function("name", "return require(name)") as (name: string) => unknown;
    const mod = dynamicRequire(pkgName) as ExpoGaodeMapModule | undefined;
    if (mod && (mod.MapView || mod.init)) {
      cachedNativeModule = mod;
      return mod;
    }
  } catch {
    // 当前处于 Expo Go 或尚未完成 prebuild，走优雅回退路径
  }

  cachedNativeModule = null;
  return null;
}

export function getAmapSdkState(): AmapSdkState {
  return currentState;
}

/**
 * 隐私合规初始化状态机：
 * - 若用户拒绝或尚未同意（consentGranted === false），严禁调用任何高德原生 SDK 初始化接口；
 * - 若用户已同意且探测到原生模块，执行合规声明 + Key 初始化，启用原生 3D 地图与混合定位；
 * - 若运行在 Expo Go（无原生模块），优雅回退至 expo-location + 高德坐标协调卡片并给出构建指引。
 */
export async function initAmapSdkWithConsent(
  consentGranted: boolean,
  keys?: AmapSdkKeys
): Promise<AmapSdkState> {
  if (!consentGranted) {
    currentState = {
      status: "declined",
      consentGranted: false,
      nativeAvailable: false,
      engineLabel: "隐私未授权（已禁用 SDK）",
      hint: "您尚未同意隐私政策，高德原生 SDK 未初始化。同意后可启用地图定位与 200m 围栏伴游。",
    };
    return currentState;
  }

  const androidKey =
    keys?.androidKey || process.env.EXPO_PUBLIC_AMAP_ANDROID_KEY || "";
  const iosKey = keys?.iosKey || process.env.EXPO_PUBLIC_AMAP_IOS_KEY || "";

  const nativeMod = getExpoGaodeMapModule();
  if (!nativeMod) {
    currentState = {
      status: "fallback_expo_location",
      consentGranted: true,
      nativeAvailable: false,
      engineLabel: "Expo Go 协调模式（expo-location）",
      hint: "当前未检测到 expo-gaode-map 原生模块，已自动回退为高德坐标雷达 + 200m 位置监听。如需 3D 原生地图，请运行 npx expo prebuild 并使用 eas build --profile development 构建开发客户端。",
    };
    return currentState;
  }

  try {
    nativeMod.updatePrivacyShow?.(true, true);
    nativeMod.updatePrivacyAgree?.(true);

    const activeKey = Platform.OS === "ios" ? iosKey : androidKey;
    if (nativeMod.init) {
      await nativeMod.init({
        androidKey: androidKey || undefined,
        iosKey: iosKey || undefined,
      });
    }

    currentState = {
      status: "initialized_native",
      consentGranted: true,
      nativeAvailable: true,
      engineLabel: "高德原生 3D SDK（已就绪）",
      hint: activeKey
        ? "已启用高德原生 3D 地图、混合定位与地理围栏。"
        : "已加载高德原生模块，请在环境变量配置 EXPO_PUBLIC_AMAP_ANDROID_KEY / IOS_KEY 以加载在线瓦片。",
    };
    return currentState;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    currentState = {
      status: "error",
      consentGranted: true,
      nativeAvailable: false,
      engineLabel: "高德原生初始化异常（已回退定位）",
      hint: "高德原生初始化失败，已自动降级为 expo-location 定位计算。",
      lastError: msg,
    };
    return currentState;
  }
}

const EARTH_RADIUS_M = 6371000;
const PI = Math.PI;
const A_AXIS = 6378245.0;
const EE = 0.006693421622965943;

function outOfChina(lat: number, lon: number): boolean {
  return lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271;
}

function transformLat(x: number, y: number): number {
  let ret =
    -100.0 +
    2.0 * x +
    3.0 * y +
    0.2 * y * y +
    0.1 * x * y +
    0.2 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(y * PI) + 40.0 * Math.sin((y / 3.0) * PI)) * 2.0) / 3.0;
  ret += ((160.0 * Math.sin((y / 12.0) * PI) + 320 * Math.sin((y * PI) / 30.0)) * 2.0) / 3.0;
  return ret;
}

function transformLon(x: number, y: number): number {
  let ret =
    300.0 +
    x +
    2.0 * y +
    0.1 * x * x +
    0.1 * x * y +
    0.1 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(x * PI) + 40.0 * Math.sin((x / 3.0) * PI)) * 2.0) / 3.0;
  ret += ((150.0 * Math.sin((x / 12.0) * PI) + 300.0 * Math.sin((x / 30.0) * PI)) * 2.0) / 3.0;
  return ret;
}

/**
 * 将 WGS-84 设备 GPS 坐标转换为高德 GCJ-02 坐标系（中国境内有效）。
 */
export function wgs84ToGcj02(lat: number, lon: number): Coordinate {
  if (outOfChina(lat, lon)) {
    return { latitude: lat, longitude: lon };
  }
  let dLat = transformLat(lon - 105.0, lat - 35.0);
  let dLon = transformLon(lon - 105.0, lat - 35.0);
  const radLat = (lat / 180.0) * PI;
  let magic = Math.sin(radLat);
  magic = 1 - EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180.0) / (((A_AXIS * (1 - EE)) / (magic * sqrtMagic)) * PI);
  dLon = (dLon * 180.0) / ((A_AXIS / sqrtMagic) * Math.cos(radLat) * PI);
  return {
    latitude: lat + dLat,
    longitude: lon + dLon,
  };
}

/**
 * 获取地标用于高德地图/距离计算的 GCJ-02 坐标。
 * 优先使用后端已下发的 gcj02_latitude / gcj02_longitude；缺失时自动转换 WGS-84 坐标。
 */
export function getLandmarkGcj02Coords(landmark: {
  latitude?: number | null;
  longitude?: number | null;
  gcj02_latitude?: number | null;
  gcj02_longitude?: number | null;
}): Coordinate | null {
  if (landmark.gcj02_latitude != null && landmark.gcj02_longitude != null) {
    return {
      latitude: landmark.gcj02_latitude,
      longitude: landmark.gcj02_longitude,
    };
  }
  if (landmark.latitude != null && landmark.longitude != null) {
    return wgs84ToGcj02(landmark.latitude, landmark.longitude);
  }
  return null;
}

/**
 * Haversine 公式计算两点间的球面距离（单位：米）。
 */
export function calculateDistanceMeters(
  lat1: number,
  lon1: number,
  lat2: number,
  lon2: number
): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) *
      Math.cos(toRad(lat2)) *
      Math.sin(dLon / 2) *
      Math.sin(dLon / 2);
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  return Math.round(EARTH_RADIUS_M * c);
}

export function formatDistanceLabel(meters: number | null): string {
  if (meters == null) return "坐标待补全";
  if (meters < 1000) return `${meters} m`;
  return `${(meters / 1000).toFixed(1)} km`;
}

/**
 * 按与用户当前 GCJ-02 坐标的距离由近到远排序地标列表。
 */
export function sortLandmarksByDistance<T extends LandmarkCoordSource>(
  landmarks: T[],
  userGcj02Coord: Coordinate | null
): LandmarkWithDistance<T>[] {
  const enriched = landmarks.map((lm) => {
    const coord = getLandmarkGcj02Coords(lm);
    const distanceMeters =
      userGcj02Coord && coord
        ? calculateDistanceMeters(
            userGcj02Coord.latitude,
            userGcj02Coord.longitude,
            coord.latitude,
            coord.longitude
          )
        : null;
    return {
      ...lm,
      coord,
      distanceMeters,
    };
  });

  return enriched.sort((a, b) => {
    if (a.distanceMeters == null && b.distanceMeters == null) return 0;
    if (a.distanceMeters == null) return 1;
    if (b.distanceMeters == null) return -1;
    return a.distanceMeters - b.distanceMeters;
  });
}
