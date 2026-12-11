import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Image,
  Linking,
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { StatusBar } from "expo-status-bar";
import * as Location from "expo-location";
import * as Speech from "expo-speech";

import {
  apiRequest,
  clearTokens,
  getAccessToken,
  getApiBaseUrl,
  loadOfflinePack,
  saveOfflinePack,
  saveTokens,
  setApiBaseUrl,
} from "./src/api/client";
import { FrameCompareModal } from "./src/components/FrameCompareModal";
import { NativeLandmarkMap } from "./src/components/NativeLandmarkMap";
import {
  loadPrivacyConsent,
  PrivacyConsentModal,
} from "./src/components/PrivacyConsentModal";
import {
  AmapSdkState,
  getAmapSdkState,
  initAmapSdkWithConsent,
} from "./src/services/amapNative";
import {
  GeofenceArrivalEvent,
  GeofenceCompanion,
} from "./src/services/geofenceCompanion";

type TabKey = "discover" | "map" | "itineraries" | "profile";

const IP_TYPES: { code: string; label: string }[] = [
  { code: "", label: "全部" },
  { code: "literature", label: "文学" },
  { code: "game", label: "游戏" },
  { code: "screen", label: "影视" },
  { code: "anime", label: "动漫" },
  { code: "history", label: "史韵" },
  { code: "music", label: "音律" },
  { code: "folklore", label: "非遗" },
];

type LandmarkItem = {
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

type ItineraryItem = {
  id: number;
  title: string;
  destination_city?: string | null;
  start_date: string;
  end_date: string;
};

type OfflinePack = {
  itinerary_id: number;
  title: string;
  destination_city?: string | null;
  days: {
    day_number: number;
    date: string;
    summary: string;
    weather_hint?: string | null;
    static_map_url?: string | null;
    stops: {
      stop_order: number;
      time_slot: string;
      landmark_name: string;
      work_title: string;
      address: string;
      amap_navigation_url?: string | null;
    }[];
  }[];
};

type WalletSnapshot = {
  balance: number;
  pro_active: boolean;
  pro_expires_at?: string | null;
  available_pass_cards: number;
  show_native_sponsors: boolean;
};

type StampItem = {
  id: number;
  landmark_id: number;
  stamp_title: string;
  verified_onsite: boolean;
  distance_meters?: number | null;
};

export default function App() {
  const [tab, setTab] = useState<TabKey>("discover");
  const [selectedType, setSelectedType] = useState<string>("");
  const [landmarks, setLandmarks] = useState<LandmarkItem[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [activeFrame, setActiveFrame] = useState<LandmarkItem | null>(null);

  // 认证与用户数据
  const [loggedIn, setLoggedIn] = useState<boolean>(false);
  const [username, setUsername] = useState<string>("");
  const [password, setPassword] = useState<string>("");
  const [apiUrlInput, setApiUrlInput] = useState<string>("");
  const [redeemInput, setRedeemInput] = useState<string>("");
  const [wallet, setWallet] = useState<WalletSnapshot | null>(null);
  const [stamps, setStamps] = useState<StampItem[]>([]);
  const [itineraries, setItineraries] = useState<ItineraryItem[]>([]);
  const [activePack, setActivePack] = useState<OfflinePack | null>(null);
  const [showPrivacyModal, setShowPrivacyModal] = useState<boolean>(false);
  const [sdkState, setSdkState] = useState<AmapSdkState>(() => getAmapSdkState());
  const [geofenceEnabled, setGeofenceEnabled] = useState<boolean>(false);
  const [geofenceEngineLabel, setGeofenceEngineLabel] = useState<string>("");
  const geofenceRef = useRef<GeofenceCompanion>(new GeofenceCompanion());

  const loadLandmarks = useCallback(async (ipType: string) => {
    setLoading(true);
    try {
      const qs = ipType ? `?ip_type=${encodeURIComponent(ipType)}&page_size=20` : "?page_size=20";
      const data = await apiRequest<{ items: LandmarkItem[] }>(`/api/v1/landmarks${qs}`, { auth: false });
      setLandmarks(data.items || []);
    } catch (err) {
      Alert.alert("加载失败", String((err as Error).message || err));
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshAccount = useCallback(async () => {
    const token = await getAccessToken();
    if (!token) {
      setLoggedIn(false);
      setWallet(null);
      setStamps([]);
      setItineraries([]);
      return;
    }
    try {
      const [w, s, it] = await Promise.all([
        apiRequest<WalletSnapshot>("/api/v1/wallet"),
        apiRequest<{ items: StampItem[] }>("/api/v1/companion/stamps"),
        apiRequest<{ items: ItineraryItem[] }>("/api/v1/itineraries"),
      ]);
      setLoggedIn(true);
      setWallet(w);
      setStamps(s.items || []);
      setItineraries(it.items || []);
    } catch {
      setLoggedIn(false);
    }
  }, []);

  useEffect(() => {
    getApiBaseUrl().then(setApiUrlInput);
    loadLandmarks(selectedType);
    refreshAccount();
  }, [loadLandmarks, refreshAccount, selectedType]);

  useEffect(() => {
    let mounted = true;
    loadPrivacyConsent().then(async (status) => {
      if (!mounted) return;
      if (status === "unknown") {
        setShowPrivacyModal(true);
        const next = await initAmapSdkWithConsent(false);
        if (mounted) setSdkState(next);
      } else {
        const next = await initAmapSdkWithConsent(status === "granted");
        if (mounted) setSdkState(next);
      }
    });
    return () => {
      mounted = false;
      geofenceRef.current.stop().catch(() => {});
    };
  }, []);

  const handleLogin = async () => {
    try {
      const data = await apiRequest<{ token: string; refresh_token?: string }>("/api/v1/auth/login", {
        method: "POST",
        auth: false,
        body: { username: username.trim(), password },
      });
      await saveTokens(data.token, data.refresh_token);
      setPassword("");
      await refreshAccount();
      Alert.alert("登录成功", "已与 Web 端数据实时同步。");
    } catch (err) {
      Alert.alert("登录失败", (err as Error).message);
    }
  };

  const handleLogout = async () => {
    await clearTokens();
    await refreshAccount();
  };

  const handleActivateCard = async (count: number) => {
    try {
      const res = await apiRequest<{ added_credits: number; added_pro_days: number }>(
        "/api/v1/wallet/pass-cards/activate",
        { method: "POST", body: { count } }
      );
      Alert.alert("山河行帖已激活", `已叠加 ${res.added_pro_days} 天 Pro 权限 + ${res.added_credits} 积分！`);
      await refreshAccount();
    } catch (err) {
      Alert.alert("激活失败", (err as Error).message);
    }
  };

  const handleRedeem = async () => {
    if (!redeemInput.trim()) return;
    try {
      const res = await apiRequest<{ added_credits: number; added_pass_cards: number }>(
        "/api/v1/wallet/redeem",
        { method: "POST", body: { code: redeemInput.trim() } }
      );
      setRedeemInput("");
      Alert.alert("兑换成功", `到账 ${res.added_credits} 积分、${res.added_pass_cards} 张山河行帖。`);
      await refreshAccount();
    } catch (err) {
      Alert.alert("兑换失败", (err as Error).message);
    }
  };

  const handleCheckin = async (lm: LandmarkItem) => {
    if (!loggedIn) {
      Alert.alert("请先登录", "登录后即可 GPS 打卡点亮数字「山河印章」。");
      setTab("profile");
      return;
    }
    let latitude: number | undefined;
    let longitude: number | undefined;
    try {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (perm.status === "granted") {
        const pos = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
        latitude = pos.coords.latitude;
        longitude = pos.coords.longitude;
      }
    } catch {
      // 定位不可用时允许云打卡纪念
    }
    try {
      const res = await apiRequest<{ stamp_title: string; verified_onsite: boolean }>("/api/v1/companion/checkins", {
        method: "POST",
        body: { landmark_id: lm.id, latitude, longitude },
      });
      Alert.alert(
        res.verified_onsite ? "实地山河印章已点亮！" : "云打卡印章已记录",
        `${res.stamp_title} 已收录至你的山河印章图鉴。`
      );
      await refreshAccount();
    } catch (err) {
      Alert.alert("打卡失败", (err as Error).message);
    }
  };

  const handlePlayAudio = async (lm: LandmarkItem) => {
    if (!loggedIn) {
      Alert.alert("请先登录", "登录后可收听 AI 伴游语音讲解（激活山河行帖 Pro 免费听）。");
      setTab("profile");
      return;
    }
    try {
      const guide = await apiRequest<{ script_text: string; cache_hit: boolean }>(
        `/api/v1/companion/landmarks/${lm.id}/audio-guide`,
        { method: "POST", body: { style: "storyteller" } }
      );
      Speech.stop();
      Speech.speak(guide.script_text, { language: "zh-CN", rate: 0.96 });
      Alert.alert("正在播报 AI 伴游讲解", guide.script_text.slice(0, 120) + "…", [
        { text: "停止播报", onPress: () => Speech.stop() },
        { text: "继续收听" },
      ]);
    } catch (err) {
      Alert.alert("无法播放", (err as Error).message);
    }
  };

  const openAmapNav = (lm: LandmarkItem) => {
    if (lm.gcj02_latitude != null && lm.gcj02_longitude != null) {
      const url = `https://uri.amap.com/navigation?to=${lm.gcj02_longitude},${lm.gcj02_latitude},${encodeURIComponent(lm.name)}&mode=walk&coordinate=gaode&callnative=1`;
      Linking.openURL(url);
    } else if (lm.latitude != null && lm.longitude != null) {
      const url = `https://uri.amap.com/navigation?to=${lm.longitude},${lm.latitude},${encodeURIComponent(lm.name)}&mode=walk&coordinate=wgs84&callnative=1`;
      Linking.openURL(url);
    } else {
      Alert.alert("暂无坐标", "该地标尚未补全坐标。");
    }
  };

  const handlePrivacyAccept = async () => {
    setShowPrivacyModal(false);
    const next = await initAmapSdkWithConsent(true);
    setSdkState(next);
  };

  const handlePrivacyDecline = async () => {
    setShowPrivacyModal(false);
    await geofenceRef.current.stop();
    setGeofenceEnabled(false);
    const next = await initAmapSdkWithConsent(false);
    setSdkState(next);
  };

  const handleGeofenceArrive = useCallback(
    (event: GeofenceArrivalEvent<LandmarkItem>) => {
      Alert.alert(
        "已抵达取景地",
        `${event.message}（距离约 ${event.distanceMeters} m）`,
        [
          {
            text: "AI 伴游讲解",
            onPress: () => handlePlayAudio(event.landmark),
          },
          {
            text: "实景同框",
            onPress: () => setActiveFrame(event.landmark),
          },
          { text: "知道了", style: "cancel" },
        ]
      );
    },
    [loggedIn]
  );

  const handleToggleGeofence = async (nextValue: boolean) => {
    if (!nextValue) {
      await geofenceRef.current.stop();
      setGeofenceEnabled(false);
      setGeofenceEngineLabel("");
      return;
    }

    if (!sdkState.consentGranted) {
      setShowPrivacyModal(true);
      return;
    }

    try {
      const res = await geofenceRef.current.start(landmarks, handleGeofenceArrive);
      setGeofenceEnabled(true);
      setGeofenceEngineLabel(
        res.engine === "amap_native" ? "高德原生围栏" : "Expo 位置监听"
      );
    } catch (err) {
      setGeofenceEnabled(false);
      Alert.alert("无法开启围栏伴游", (err as Error).message);
    }
  };

  const handleCacheOfflinePack = async (itineraryId: number) => {
    try {
      const pack = await apiRequest<OfflinePack>(`/api/v1/companion/itineraries/${itineraryId}/offline-pack`);
      await saveOfflinePack(itineraryId, pack);
      setActivePack(pack);
      Alert.alert("离线巡礼包已保存", "即使在山区无信号环境也可随时打开查看。");
    } catch {
      const cached = await loadOfflinePack<OfflinePack>(itineraryId);
      if (cached) {
        setActivePack(cached);
        Alert.alert("已切换离线缓存", "当前网络不可用，已为你打开本地保存的巡礼包。");
      } else {
        Alert.alert("加载失败", "网络不可用且本地尚未缓存该行程。");
      }
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar style="dark" />
      <View style={styles.header}>
        <View style={styles.brandRow}>
          <View style={styles.seal}><Text style={styles.sealText}>印</Text></View>
          <Text style={styles.brandTitle}>山河印迹 · WORLDMARK</Text>
        </View>
      </View>

      <ScrollView style={styles.body} contentContainerStyle={styles.bodyInner}>
        {tab === "discover" && (
          <>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipBar}>
              {IP_TYPES.map((item) => (
                <Pressable
                  key={item.code}
                  style={[styles.chip, selectedType === item.code && styles.chipActive]}
                  onPress={() => setSelectedType(item.code)}
                >
                  <Text style={[styles.chipText, selectedType === item.code && styles.chipTextActive]}>
                    {item.label}
                  </Text>
                </Pressable>
              ))}
            </ScrollView>

            {loading ? (
              <ActivityIndicator style={{ marginTop: 32 }} color="#A82E27" />
            ) : (
              landmarks.map((lm) => (
                <View key={lm.id} style={styles.card}>
                  <Text style={styles.meta}>《{lm.work_title}》 · {lm.city_name || "文化地标"}</Text>
                  <Text style={styles.cardTitle}>{lm.name}</Text>
                  <Text style={styles.desc} numberOfLines={3}>{lm.description}</Text>
                  <View style={styles.actionsRow}>
                    <Pressable style={styles.actionBtn} onPress={() => handlePlayAudio(lm)}>
                      <Text style={styles.actionText}>AI 伴游</Text>
                    </Pressable>
                    <Pressable style={styles.actionBtn} onPress={() => handleCheckin(lm)}>
                      <Text style={styles.actionText}>打卡印章</Text>
                    </Pressable>
                    <Pressable style={styles.actionBtn} onPress={() => setActiveFrame(lm)}>
                      <Text style={styles.actionText}>实景同框</Text>
                    </Pressable>
                    <Pressable style={styles.actionBtn} onPress={() => openAmapNav(lm)}>
                      <Text style={styles.actionText}>高德导航</Text>
                    </Pressable>
                  </View>
                </View>
              ))
            )}
          </>
        )}

        {tab === "map" && (
          <NativeLandmarkMap
            landmarks={landmarks}
            sdkState={sdkState}
            geofenceEnabled={geofenceEnabled}
            geofenceEngineLabel={geofenceEngineLabel}
            onToggleGeofence={handleToggleGeofence}
            onRequestConsent={() => setShowPrivacyModal(true)}
            onPlayAudio={handlePlayAudio}
            onCheckin={handleCheckin}
            onOpenFrame={(lm) => setActiveFrame(lm)}
            onOpenNav={openAmapNav}
          />
        )}

        {tab === "itineraries" && (
          <View>
            <Text style={styles.sectionTitle}>我的双端同步行程</Text>
            {!loggedIn ? (
              <Text style={styles.meta}>请先在「我的」页面登录，即可实时同步 Web 端行程并下载无网离线巡礼包。</Text>
            ) : itineraries.length === 0 ? (
              <Text style={styles.meta}>暂无行程，在 Web 端生成后此处自动同步。</Text>
            ) : (
              itineraries.map((it) => (
                <View key={it.id} style={styles.card}>
                  <Text style={styles.cardTitle}>{it.title}</Text>
                  <Text style={styles.meta}>{it.destination_city || "多城"} · {it.start_date} ~ {it.end_date}</Text>
                  <Pressable style={styles.primaryBtn} onPress={() => handleCacheOfflinePack(it.id)}>
                    <Text style={styles.primaryBtnText}>离线缓存 / 查看巡礼包</Text>
                  </Pressable>
                </View>
              ))
            )}
            {activePack && (
              <View style={styles.card}>
                <Text style={styles.sectionTitle}>离线巡礼包：{activePack.title}</Text>
                {activePack.days.map((d) => (
                  <View key={d.day_number} style={styles.offlineDayBlock}>
                    <Text style={styles.cardTitle}>第 {d.day_number} 天（{d.date}）</Text>
                    {d.weather_hint ? (
                      <Text style={styles.weatherBadge}>天气提示：{d.weather_hint}</Text>
                    ) : null}
                    <Text style={styles.desc}>{d.summary}</Text>
                    {d.static_map_url ? (
                      <Image
                        source={{ uri: d.static_map_url }}
                        style={styles.staticMapImage}
                        resizeMode="cover"
                      />
                    ) : null}
                    {d.stops.map((s) => (
                      <Text key={s.stop_order} style={styles.meta}>
                        • {s.time_slot} {s.landmark_name}（{s.address}）
                      </Text>
                    ))}
                  </View>
                ))}
              </View>
            )}
          </View>
        )}

        {tab === "profile" && (
          <View>
            <View style={styles.card}>
              <Text style={styles.sectionTitle}>后端服务器地址（局域网联调）</Text>
              <TextInput
                style={styles.input}
                value={apiUrlInput}
                onChangeText={setApiUrlInput}
                placeholder="http://192.168.x.x:8000"
                autoCapitalize="none"
              />
              <Pressable
                style={styles.actionBtn}
                onPress={async () => {
                  await setApiBaseUrl(apiUrlInput);
                  await loadLandmarks(selectedType);
                  await refreshAccount();
                  Alert.alert("已切换后端地址", apiUrlInput);
                }}
              >
                <Text style={styles.actionText}>保存并重连</Text>
              </Pressable>
            </View>

            {!loggedIn ? (
              <View style={styles.card}>
                <Text style={styles.sectionTitle}>登录山河印迹</Text>
                <TextInput
                  style={styles.input}
                  value={username}
                  onChangeText={setUsername}
                  placeholder="用户名"
                  autoCapitalize="none"
                />
                <TextInput
                  style={styles.input}
                  value={password}
                  onChangeText={setPassword}
                  placeholder="密码"
                  secureTextEntry
                />
                <Pressable style={styles.primaryBtn} onPress={handleLogin}>
                  <Text style={styles.primaryBtnText}>立即登录</Text>
                </Pressable>
              </View>
            ) : (
              <>
                <View style={styles.card}>
                  <Text style={styles.sectionTitle}>山河行帖与积分</Text>
                  <Text style={styles.desc}>可用积分：{wallet?.balance ?? 0}</Text>
                  <Text style={styles.desc}>
                    Pro 会员：{wallet?.pro_active ? "生效中（全站免广告 + 伴游语音免费）" : "未激活"}
                  </Text>
                  <Text style={styles.desc}>卡包可用「山河行帖」：{wallet?.available_pass_cards ?? 0} 张</Text>
                  {(wallet?.available_pass_cards ?? 0) > 0 && (
                    <View style={styles.actionsRow}>
                      <Pressable style={styles.primaryBtn} onPress={() => handleActivateCard(1)}>
                        <Text style={styles.primaryBtnText}>激活 1 张行帖</Text>
                      </Pressable>
                      {(wallet?.available_pass_cards ?? 0) > 1 && (
                        <Pressable
                          style={styles.actionBtn}
                          onPress={() => handleActivateCard(wallet?.available_pass_cards ?? 1)}
                        >
                          <Text style={styles.actionText}>叠加激活全部</Text>
                        </Pressable>
                      )}
                    </View>
                  )}
                  <TextInput
                    style={[styles.input, { marginTop: 12 }]}
                    value={redeemInput}
                    onChangeText={setRedeemInput}
                    placeholder="输入 16 位兑换码"
                    autoCapitalize="characters"
                  />
                  <Pressable style={styles.actionBtn} onPress={handleRedeem}>
                    <Text style={styles.actionText}>核销兑换码</Text>
                  </Pressable>
                  <Pressable style={[styles.actionBtn, { marginTop: 10 }]} onPress={handleLogout}>
                    <Text style={styles.actionText}>退出登录</Text>
                  </Pressable>
                </View>

                <View style={styles.card}>
                  <Text style={styles.sectionTitle}>我的数字「山河印章」（{stamps.length} 枚）</Text>
                  {stamps.length === 0 ? (
                    <Text style={styles.meta}>前往地标打卡点亮你的第一枚山河印章吧！</Text>
                  ) : (
                    stamps.map((st) => (
                      <Text key={st.id} style={styles.desc}>
                        [印] {st.stamp_title} · {st.verified_onsite ? "实地认证" : "云打卡"}
                      </Text>
                    ))
                  )}
                </View>
              </>
            )}
          </View>
        )}
      </ScrollView>

      <View style={styles.tabBar}>
        {(
          [
            ["discover", "发现"],
            ["map", "地图"],
            ["itineraries", "行程"],
            ["profile", "我的"],
          ] as [TabKey, string][]
        ).map(([key, label]) => (
          <Pressable key={key} style={styles.tabItem} onPress={() => setTab(key)}>
            <Text style={[styles.tabLabel, tab === key && styles.tabLabelActive]}>{label}</Text>
          </Pressable>
        ))}
      </View>

      <FrameCompareModal
        visible={activeFrame !== null}
        landmarkName={activeFrame?.name || ""}
        workTitle={activeFrame?.work_title || ""}
        address={activeFrame?.normalized_address || ""}
        latitude={activeFrame?.latitude}
        longitude={activeFrame?.longitude}
        onClose={() => setActiveFrame(null)}
      />

      <PrivacyConsentModal
        visible={showPrivacyModal}
        onAccept={handlePrivacyAccept}
        onDecline={handlePrivacyDecline}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: "#FAF6EE" },
  header: { paddingHorizontal: 16, paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: "#E5DEC9" },
  brandRow: { flexDirection: "row", alignItems: "center", gap: 8 },
  seal: { width: 26, height: 26, borderRadius: 4, backgroundColor: "#A82E27", alignItems: "center", justifyContent: "center" },
  sealText: { color: "#FFF", fontWeight: "700", fontSize: 13 },
  brandTitle: { fontSize: 17, fontWeight: "700", color: "#222" },
  body: { flex: 1 },
  bodyInner: { padding: 14, paddingBottom: 30 },
  chipBar: { marginBottom: 12 },
  chip: { paddingVertical: 6, paddingHorizontal: 14, borderRadius: 18, borderWidth: 1, borderColor: "#D4CBB8", marginRight: 8, backgroundColor: "#FFF" },
  chipActive: { backgroundColor: "#A82E27", borderColor: "#A82E27" },
  chipText: { fontSize: 13, color: "#444" },
  chipTextActive: { color: "#FFF", fontWeight: "600" },
  card: { backgroundColor: "#FFF", borderRadius: 12, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: "#EAE3D2" },
  sectionTitle: { fontSize: 16, fontWeight: "700", color: "#222", marginBottom: 8 },
  cardTitle: { fontSize: 17, fontWeight: "700", color: "#222", marginTop: 2 },
  meta: { fontSize: 12, color: "#777", marginTop: 2 },
  desc: { fontSize: 13, color: "#444", marginTop: 6, lineHeight: 20 },
  actionsRow: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 10 },
  actionBtn: { paddingVertical: 7, paddingHorizontal: 12, borderRadius: 8, borderWidth: 1, borderColor: "#C8BFA8", backgroundColor: "#FAF6EE", alignItems: "center" },
  actionText: { fontSize: 12, color: "#333", fontWeight: "600" },
  primaryBtn: { marginTop: 10, paddingVertical: 10, paddingHorizontal: 14, borderRadius: 8, backgroundColor: "#A82E27", alignItems: "center" },
  primaryBtnText: { color: "#FFF", fontSize: 13, fontWeight: "700" },
  input: { borderWidth: 1, borderColor: "#D4CBB8", borderRadius: 8, paddingHorizontal: 10, paddingVertical: 8, marginBottom: 8, backgroundColor: "#FAF6EE" },
  tabBar: { flexDirection: "row", borderTopWidth: 1, borderTopColor: "#E5DEC9", backgroundColor: "#FFF", paddingVertical: 10 },
  tabItem: { flex: 1, alignItems: "center" },
  tabLabel: { fontSize: 13, color: "#777" },
  tabLabelActive: { color: "#A82E27", fontWeight: "700" },
  offlineDayBlock: {
    marginTop: 10,
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: "#EFE9D8",
  },
  weatherBadge: {
    marginTop: 4,
    fontSize: 12,
    color: "#8B5A2B",
    backgroundColor: "#FAF6EE",
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 6,
    alignSelf: "flex-start",
    overflow: "hidden",
  },
  staticMapImage: {
    width: "100%",
    height: 160,
    borderRadius: 10,
    marginTop: 8,
    marginBottom: 6,
    backgroundColor: "#EFE9D8",
  },
});
