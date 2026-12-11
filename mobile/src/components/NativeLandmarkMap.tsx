import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Pressable, StyleSheet, Switch, Text, View } from "react-native";
import * as Location from "expo-location";

import {
  AmapSdkState,
  Coordinate,
  formatDistanceLabel,
  getExpoGaodeMapModule,
  LandmarkCoordSource,
  LandmarkWithDistance,
  sortLandmarksByDistance,
  wgs84ToGcj02,
} from "../services/amapNative";

const IP_TYPE_LABELS: Record<string, string> = {
  literature: "文学",
  game: "游戏",
  screen: "影视",
  anime: "动漫",
  history: "史韵",
  music: "音律",
  folklore: "非遗",
};

type Props<T extends LandmarkCoordSource> = {
  landmarks: T[];
  sdkState: AmapSdkState;
  geofenceEnabled: boolean;
  geofenceEngineLabel?: string;
  onToggleGeofence: (nextValue: boolean) => void;
  onRequestConsent: () => void;
  onPlayAudio: (landmark: T) => void;
  onCheckin: (landmark: T) => void;
  onOpenFrame: (landmark: T) => void;
  onOpenNav: (landmark: T) => void;
};

/**
 * 移动端「地图」Tab 核心视图：
 * - 真机原生包（Development Build / 正式包）下渲染高德原生 3D `MapView` + 分类标注 + 当前定位蓝点；
 * - Expo Go 下优雅回退为高德原生状态卡片 + 按实时 GCJ-02 距离排序的附近地标雷达列表；
 * - 选中任意地标即联动底部伴游卡片（AI 伴游 / 打卡印章 / 实景同框 / 高德导航）。
 */
export function NativeLandmarkMap<T extends LandmarkCoordSource>({
  landmarks,
  sdkState,
  geofenceEnabled,
  geofenceEngineLabel,
  onToggleGeofence,
  onRequestConsent,
  onPlayAudio,
  onCheckin,
  onOpenFrame,
  onOpenNav,
}: Props<T>) {
  const [userCoord, setUserCoord] = useState<Coordinate | null>(null);
  const [locating, setLocating] = useState<boolean>(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const refreshLocation = useCallback(async () => {
    if (!sdkState.consentGranted) return;
    setLocating(true);
    try {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (perm.status === "granted") {
        const pos = await Location.getCurrentPositionAsync({
          accuracy: Location.Accuracy.Balanced,
        });
        setUserCoord(wgs84ToGcj02(pos.coords.latitude, pos.coords.longitude));
      }
    } catch {
      // 定位不可用时保持已有状态
    } finally {
      setLocating(false);
    }
  }, [sdkState.consentGranted]);

  useEffect(() => {
    if (sdkState.consentGranted) {
      refreshLocation();
    }
  }, [sdkState.consentGranted, refreshLocation]);

  const sortedLandmarks = useMemo(
    () => sortLandmarksByDistance(landmarks, userCoord),
    [landmarks, userCoord]
  );

  const selectedLandmark: LandmarkWithDistance<T> | null = useMemo(() => {
    if (sortedLandmarks.length === 0) return null;
    if (selectedId != null) {
      const found = sortedLandmarks.find((item) => item.id === selectedId);
      if (found) return found;
    }
    return sortedLandmarks[0];
  }, [sortedLandmarks, selectedId]);

  const nativeMod = getExpoGaodeMapModule();
  const NativeMapView = nativeMod?.MapView;
  const NativeMarker = nativeMod?.Marker;
  const canRenderNativeMap =
    sdkState.status === "initialized_native" && Boolean(NativeMapView);

  const initialCenter =
    userCoord ||
    sortedLandmarks.find((item) => item.coord !== null)?.coord || {
      latitude: 30.2592,
      longitude: 120.1489,
    };

  return (
    <View>
      {/* 引擎状态与 200m 地理围栏开关卡片 */}
      <View style={styles.statusCard}>
        <View style={styles.statusHeader}>
          <View style={styles.statusTitleWrap}>
            <Text style={styles.statusEyebrow}>高德原生地图与围栏伴游</Text>
            <Text style={styles.statusEngine}>{sdkState.engineLabel}</Text>
          </View>
          {sdkState.consentGranted ? (
            <Pressable style={styles.locateBtn} onPress={refreshLocation}>
              <Text style={styles.locateBtnText}>
                {locating ? "定位中…" : "刷新位置"}
              </Text>
            </Pressable>
          ) : (
            <Pressable style={styles.consentBtn} onPress={onRequestConsent}>
              <Text style={styles.consentBtnText}>授权开启</Text>
            </Pressable>
          )}
        </View>

        <Text style={styles.statusHint}>{sdkState.hint}</Text>

        {userCoord && (
          <Text style={styles.coordBadge}>
            当前 GCJ-02 坐标：{userCoord.latitude.toFixed(4)}°N, {userCoord.longitude.toFixed(4)}°E
          </Text>
        )}

        <View style={styles.geofenceRow}>
          <View style={{ flex: 1, paddingRight: 10 }}>
            <Text style={styles.geofenceTitle}>开启 200m 地理围栏自动伴游</Text>
            <Text style={styles.geofenceSub}>
              {geofenceEnabled
                ? `已启用（${geofenceEngineLabel || "位置监听"}），走近取景地 200 米自动提醒`
                : "关闭中：开启后步入地标 200m 范围自动弹出伴游讲解"}
            </Text>
          </View>
          <Switch
            value={geofenceEnabled}
            onValueChange={onToggleGeofence}
            trackColor={{ false: "#D4CBB8", true: "#D87A72" }}
            thumbColor={geofenceEnabled ? "#A82E27" : "#F5F1E6"}
          />
        </View>
      </View>

      {/* 原生高德 3D 地图视图 或 Expo Go 雷达列表 */}
      {canRenderNativeMap && NativeMapView ? (
        <View style={styles.nativeMapShell}>
          <NativeMapView
            style={styles.nativeMap}
            showsUserLocation
            showsCompass
            mapType={0}
            initialCameraPosition={{
              target: initialCenter,
              zoom: 13,
              tilt: 35,
            }}
          >
            {NativeMarker &&
              sortedLandmarks.map((lm) =>
                lm.coord ? (
                  <NativeMarker
                    key={lm.id}
                    position={lm.coord}
                    title={lm.name}
                    snippet={`《${lm.work_title}》· ${IP_TYPE_LABELS[lm.ip_type] || lm.ip_type}`}
                    onPress={() => setSelectedId(lm.id)}
                  />
                ) : null
              )}
          </NativeMapView>
          <Text style={styles.mapCaption}>
            已加载高德原生 3D 视图（共 {sortedLandmarks.filter((l) => l.coord).length} 处坐标标注），点击地图标记切换底部伴游卡片
          </Text>
        </View>
      ) : (
        <View style={styles.radarCard}>
          <Text style={styles.sectionTitle}>附近地标实时距离雷达（GCJ-02）</Text>
          <Text style={styles.radarMeta}>
            按当前定位由近及远排序，点击地标即可联动下方伴游卡片
          </Text>
          {sortedLandmarks.length === 0 ? (
            <Text style={styles.emptyText}>暂无地标数据，请先在「发现」页加载。</Text>
          ) : (
            sortedLandmarks.slice(0, 12).map((lm) => {
              const isSelected = selectedLandmark?.id === lm.id;
              return (
                <Pressable
                  key={lm.id}
                  style={[styles.radarItem, isSelected && styles.radarItemActive]}
                  onPress={() => setSelectedId(lm.id)}
                >
                  <View style={{ flex: 1 }}>
                    <Text style={styles.radarName}>
                      {lm.name}
                      <Text style={styles.radarTag}>
                        {" "}
                        · {IP_TYPE_LABELS[lm.ip_type] || lm.ip_type}
                      </Text>
                    </Text>
                    <Text style={styles.radarSub} numberOfLines={1}>
                      《{lm.work_title}》 · {lm.normalized_address}
                    </Text>
                  </View>
                  <View style={styles.distPill}>
                    <Text style={styles.distPillText}>
                      {formatDistanceLabel(lm.distanceMeters)}
                    </Text>
                  </View>
                </Pressable>
              );
            })
          )}
        </View>
      )}

      {/* 底部联动操作卡片 */}
      {selectedLandmark && (
        <View style={styles.detailCard}>
          <View style={styles.detailHeader}>
            <Text style={styles.detailEyebrow}>
              已选中取景地 · 《{selectedLandmark.work_title}》
            </Text>
            <Text style={styles.detailDist}>
              {formatDistanceLabel(selectedLandmark.distanceMeters)}
            </Text>
          </View>
          <Text style={styles.detailTitle}>{selectedLandmark.name}</Text>
          <Text style={styles.detailAddress}>{selectedLandmark.normalized_address}</Text>
          {selectedLandmark.coord && (
            <Text style={styles.detailCoord}>
              高德坐标：{selectedLandmark.coord.latitude.toFixed(5)},{" "}
              {selectedLandmark.coord.longitude.toFixed(5)}
            </Text>
          )}
          <View style={styles.actionsRow}>
            <Pressable
              style={styles.actionBtn}
              onPress={() => onPlayAudio(selectedLandmark)}
            >
              <Text style={styles.actionText}>AI 伴游</Text>
            </Pressable>
            <Pressable
              style={styles.actionBtn}
              onPress={() => onCheckin(selectedLandmark)}
            >
              <Text style={styles.actionText}>打卡印章</Text>
            </Pressable>
            <Pressable
              style={styles.actionBtn}
              onPress={() => onOpenFrame(selectedLandmark)}
            >
              <Text style={styles.actionText}>实景同框</Text>
            </Pressable>
            <Pressable
              style={styles.primaryActionBtn}
              onPress={() => onOpenNav(selectedLandmark)}
            >
              <Text style={styles.primaryActionText}>高德导航</Text>
            </Pressable>
          </View>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  statusCard: {
    backgroundColor: "#FFF",
    borderRadius: 12,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: "#EAE3D2",
  },
  statusHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  statusTitleWrap: {
    flex: 1,
    paddingRight: 8,
  },
  statusEyebrow: {
    fontSize: 11,
    color: "#A82E27",
    fontWeight: "700",
  },
  statusEngine: {
    fontSize: 15,
    fontWeight: "700",
    color: "#222",
    marginTop: 2,
  },
  locateBtn: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 8,
    backgroundColor: "#FAF6EE",
    borderWidth: 1,
    borderColor: "#C8BFA8",
  },
  locateBtnText: {
    fontSize: 12,
    color: "#333",
    fontWeight: "600",
  },
  consentBtn: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 8,
    backgroundColor: "#A82E27",
  },
  consentBtnText: {
    fontSize: 12,
    color: "#FFF",
    fontWeight: "700",
  },
  statusHint: {
    fontSize: 12,
    color: "#555",
    lineHeight: 18,
    marginTop: 8,
  },
  coordBadge: {
    fontSize: 11,
    color: "#6B5E4C",
    marginTop: 6,
    fontWeight: "600",
  },
  geofenceRow: {
    flexDirection: "row",
    alignItems: "center",
    marginTop: 12,
    paddingTop: 12,
    borderTopWidth: 1,
    borderTopColor: "#EFE9D8",
  },
  geofenceTitle: {
    fontSize: 14,
    fontWeight: "700",
    color: "#222",
  },
  geofenceSub: {
    fontSize: 12,
    color: "#666",
    marginTop: 2,
    lineHeight: 17,
  },
  nativeMapShell: {
    backgroundColor: "#FFF",
    borderRadius: 12,
    overflow: "hidden",
    borderWidth: 1,
    borderColor: "#EAE3D2",
    marginBottom: 12,
  },
  nativeMap: {
    height: 300,
    width: "100%",
  },
  mapCaption: {
    fontSize: 11,
    color: "#666",
    padding: 10,
    backgroundColor: "#FAF6EE",
  },
  radarCard: {
    backgroundColor: "#FFF",
    borderRadius: 12,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: "#EAE3D2",
  },
  sectionTitle: {
    fontSize: 15,
    fontWeight: "700",
    color: "#222",
  },
  radarMeta: {
    fontSize: 12,
    color: "#777",
    marginTop: 2,
    marginBottom: 10,
  },
  emptyText: {
    fontSize: 13,
    color: "#777",
    paddingVertical: 12,
  },
  radarItem: {
    flexDirection: "row",
    alignItems: "center",
    paddingVertical: 10,
    paddingHorizontal: 10,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: "#EFE9D8",
    backgroundColor: "#FAF6EE",
    marginBottom: 8,
  },
  radarItemActive: {
    borderColor: "#A82E27",
    backgroundColor: "#FDF5F4",
  },
  radarName: {
    fontSize: 14,
    fontWeight: "700",
    color: "#222",
  },
  radarTag: {
    fontSize: 12,
    fontWeight: "500",
    color: "#A82E27",
  },
  radarSub: {
    fontSize: 12,
    color: "#666",
    marginTop: 2,
  },
  distPill: {
    paddingVertical: 4,
    paddingHorizontal: 8,
    borderRadius: 12,
    backgroundColor: "#FFF",
    borderWidth: 1,
    borderColor: "#D4CBB8",
    marginLeft: 8,
  },
  distPillText: {
    fontSize: 11,
    fontWeight: "700",
    color: "#A82E27",
  },
  detailCard: {
    backgroundColor: "#FFF",
    borderRadius: 12,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1.5,
    borderColor: "#A82E27",
  },
  detailHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  detailEyebrow: {
    fontSize: 12,
    color: "#A82E27",
    fontWeight: "700",
  },
  detailDist: {
    fontSize: 12,
    color: "#A82E27",
    fontWeight: "700",
  },
  detailTitle: {
    fontSize: 18,
    fontWeight: "700",
    color: "#222",
    marginTop: 4,
  },
  detailAddress: {
    fontSize: 12,
    color: "#555",
    marginTop: 2,
  },
  detailCoord: {
    fontSize: 11,
    color: "#888",
    marginTop: 4,
  },
  actionsRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
    marginTop: 12,
  },
  actionBtn: {
    paddingVertical: 8,
    paddingHorizontal: 12,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: "#C8BFA8",
    backgroundColor: "#FAF6EE",
  },
  actionText: {
    fontSize: 12,
    color: "#333",
    fontWeight: "600",
  },
  primaryActionBtn: {
    paddingVertical: 8,
    paddingHorizontal: 14,
    borderRadius: 8,
    backgroundColor: "#A82E27",
  },
  primaryActionText: {
    fontSize: 12,
    color: "#FFF",
    fontWeight: "700",
  },
});
