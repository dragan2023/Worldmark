import * as Location from "expo-location";
import {
  calculateDistanceMeters,
  getAmapSdkState,
  getExpoGaodeMapModule,
  getLandmarkGcj02Coords,
  LandmarkCoordSource,
  wgs84ToGcj02,
} from "./amapNative";

export const DEFAULT_GEOFENCE_RADIUS_METERS = 200;
const DEFAULT_COOLDOWN_MS = 10 * 60 * 1000; // 同一地标 10 分钟内不重复弹窗

export type GeofenceArrivalEvent<T extends LandmarkCoordSource = LandmarkCoordSource> = {
  landmark: T;
  distanceMeters: number;
  message: string;
  triggeredAt: number;
  engine: "amap_native" | "expo_location";
};

export type GeofenceStartOptions = {
  radiusMeters?: number;
  cooldownMs?: number;
};

/**
 * 200m 地理围栏自动伴游监测器：
 * - 优先使用高德原生围栏 API（当原生模块已加载且提供 addGeofence / onGeofenceEvent 时）；
 * - 未安装原生模块时基于 `expo-location` 高精度位置监听实现同等 200m 围栏触发；
 * - 内置防抖与冷却去重，步入 200m 范围时触发「已抵达《作品》取景地：地标名」回调。
 */
export class GeofenceCompanion {
  private locationSub: Location.LocationSubscription | null = null;
  private nativeSub: { remove: () => void } | null = null;
  private active = false;
  private lastTriggeredAt = new Map<number, number>();
  private lastCheckAt = 0;

  isRunning(): boolean {
    return this.active;
  }

  resetHistory(): void {
    this.lastTriggeredAt.clear();
  }

  async start<T extends LandmarkCoordSource>(
    landmarks: T[],
    onArrive: (event: GeofenceArrivalEvent<T>) => void,
    options: GeofenceStartOptions = {}
  ): Promise<{ engine: "amap_native" | "expo_location" }> {
    await this.stop();

    const sdkState = getAmapSdkState();
    if (!sdkState.consentGranted) {
      throw new Error("请先同意隐私政策与高德地图服务授权后再开启地理围栏。");
    }

    const radiusMeters = options.radiusMeters ?? DEFAULT_GEOFENCE_RADIUS_METERS;
    const cooldownMs = options.cooldownMs ?? DEFAULT_COOLDOWN_MS;
    const targets = landmarks
      .map((lm) => ({ landmark: lm, coord: getLandmarkGcj02Coords(lm) }))
      .filter((item): item is { landmark: T; coord: { latitude: number; longitude: number } } => item.coord !== null);

    if (targets.length === 0) {
      throw new Error("当前地标列表暂无有效坐标，无法建立地理围栏。");
    }

    const perm = await Location.requestForegroundPermissionsAsync();
    if (perm.status !== "granted") {
      throw new Error("未获得位置权限，无法开启 200m 地理围栏自动伴游。");
    }

    const nativeMod = getExpoGaodeMapModule();
    if (
      sdkState.nativeAvailable &&
      nativeMod?.addGeofence &&
      nativeMod?.onGeofenceEvent
    ) {
      const targetMap = new Map<string, T>();
      for (const item of targets.slice(0, 50)) {
        const gid = `landmark_${item.landmark.id}`;
        targetMap.set(gid, item.landmark);
        await nativeMod.addGeofence({
          id: gid,
          latitude: item.coord.latitude,
          longitude: item.coord.longitude,
          radius: radiusMeters,
        });
      }

      this.nativeSub = nativeMod.onGeofenceEvent((evt) => {
        const gid = evt.customId || "";
        const lm = targetMap.get(gid);
        if (!lm) return;
        const now = Date.now();
        const prev = this.lastTriggeredAt.get(lm.id) ?? 0;
        if (now - prev < cooldownMs) return;
        this.lastTriggeredAt.set(lm.id, now);
        onArrive({
          landmark: lm,
          distanceMeters: radiusMeters,
          message: `已抵达《${lm.work_title}》取景地：${lm.name}`,
          triggeredAt: now,
          engine: "amap_native",
        });
      });

      this.active = true;
      return { engine: "amap_native" };
    }

    // 回退方案：使用 expo-location 实时监听 + GCJ-02 200m 距离判定
    const evaluatePosition = (lat: number, lon: number) => {
      const now = Date.now();
      if (now - this.lastCheckAt < 1500) return; // 1.5s 防抖
      this.lastCheckAt = now;

      const userGcj = wgs84ToGcj02(lat, lon);
      for (const item of targets) {
        const dist = calculateDistanceMeters(
          userGcj.latitude,
          userGcj.longitude,
          item.coord.latitude,
          item.coord.longitude
        );
        if (dist <= radiusMeters) {
          const prev = this.lastTriggeredAt.get(item.landmark.id) ?? 0;
          if (now - prev >= cooldownMs) {
            this.lastTriggeredAt.set(item.landmark.id, now);
            onArrive({
              landmark: item.landmark,
              distanceMeters: dist,
              message: `已抵达《${item.landmark.work_title}》取景地：${item.landmark.name}`,
              triggeredAt: now,
              engine: "expo_location",
            });
            break;
          }
        }
      }
    };

    try {
      const initialPos = await Location.getCurrentPositionAsync({
        accuracy: Location.Accuracy.Balanced,
      });
      evaluatePosition(initialPos.coords.latitude, initialPos.coords.longitude);
    } catch {
      // 首次获取失败不阻断后续持续监听
    }

    this.locationSub = await Location.watchPositionAsync(
      {
        accuracy: Location.Accuracy.High,
        timeInterval: 5000,
        distanceInterval: 15,
      },
      (pos) => {
        evaluatePosition(pos.coords.latitude, pos.coords.longitude);
      }
    );

    this.active = true;
    return { engine: "expo_location" };
  }

  async stop(): Promise<void> {
    this.active = false;
    if (this.locationSub) {
      this.locationSub.remove();
      this.locationSub = null;
    }
    if (this.nativeSub) {
      this.nativeSub.remove();
      this.nativeSub = null;
    }
    const nativeMod = getExpoGaodeMapModule();
    if (nativeMod?.removeAllGeofences) {
      try {
        await nativeMod.removeAllGeofences();
      } catch {
        // 忽略清理异常
      }
    }
  }
}
