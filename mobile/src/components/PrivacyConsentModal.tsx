import React from "react";
import { Linking, Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import AsyncStorage from "@react-native-async-storage/async-storage";

export const PRIVACY_CONSENT_STORAGE_KEY = "worldmark_privacy_consent_v1";

export type PrivacyConsentStatus = "unknown" | "granted" | "declined";

export async function loadPrivacyConsent(): Promise<PrivacyConsentStatus> {
  try {
    const val = await AsyncStorage.getItem(PRIVACY_CONSENT_STORAGE_KEY);
    if (val === "granted") return "granted";
    if (val === "declined") return "declined";
    return "unknown";
  } catch {
    return "unknown";
  }
}

export async function savePrivacyConsent(granted: boolean): Promise<void> {
  await AsyncStorage.setItem(PRIVACY_CONSENT_STORAGE_KEY, granted ? "granted" : "declined");
}

type Props = {
  visible: boolean;
  onAccept: () => void;
  onDecline: () => void;
};

/**
 * 国内应用市场上架合规：首次启动《隐私政策与高德地图服务授权说明》弹窗。
 * 未经用户明确同意，严禁初始化高德原生 SDK 或采集设备定位/标识符。
 */
export function PrivacyConsentModal({ visible, onAccept, onDecline }: Props) {
  const handleAccept = async () => {
    await savePrivacyConsent(true);
    onAccept();
  };

  const handleDecline = async () => {
    await savePrivacyConsent(false);
    onDecline();
  };

  const openAmapPrivacy = () => {
    Linking.openURL("https://lbs.amap.com/pages/privacy/").catch(() => {});
  };

  return (
    <Modal visible={visible} animationType="fade" transparent onRequestClose={handleDecline}>
      <View style={styles.backdrop}>
        <View style={styles.card}>
          <Text style={styles.eyebrow}>隐私合规授权 · 首次启动提示</Text>
          <Text style={styles.title}>隐私政策与高德地图服务授权说明</Text>

          <ScrollView style={styles.scrollArea} showsVerticalScrollIndicator>
            <Text style={styles.paragraph}>
              欢迎使用「山河印迹 · WORLDMARK」。我们高度重视您的个人信息与位置隐私安全，在您开始使用地图探索、实地打卡与 AI 伴游服务前，请仔细阅读以下说明：
            </Text>

            <Text style={styles.subTitle}>1. 位置权限用途说明</Text>
            <Text style={styles.paragraph}>
              • 前台定位权限（精确/粗略位置）：用于计算您与附近文化 IP 地标的实时距离、在地图上展示当前位置蓝点，以及实地打卡点亮数字「山河印章」。{"\n"}
              • 后台定位权限（可选）：仅在您主动开启「200m 地理围栏自动伴游」开关后使用，用于在您走近取景地 200 米范围时自动触发到达提醒与 AI 伴游讲解。
            </Text>

            <Text style={styles.subTitle}>2. 高德地图开放平台 SDK 接入说明</Text>
            <Text style={styles.paragraph}>
              本应用集成了高德地图开放平台（AutoNavi）原生地图与定位 SDK（expo-gaode-map），用于提供 3D 地图渲染、混合定位及地理围栏能力。在您点击“同意并继续”之前，我们不会初始化高德原生 SDK，也不会收集您的位置或设备信息。
            </Text>
            <Pressable onPress={openAmapPrivacy}>
              <Text style={styles.linkText}>查看《高德地图开放平台隐私权政策》↗</Text>
            </Pressable>

            <Text style={styles.subTitle}>3. 拒绝授权的影响</Text>
            <Text style={styles.paragraph}>
              如您暂不同意，我们将不会初始化高德原生定位与地图 SDK，您仍可浏览基础文化地标图文内容，但无法使用地图定位、200m 地理围栏自动伴游与实地打卡功能。您可随时在「地图」页重新授权开启。
            </Text>
          </ScrollView>

          <View style={styles.actions}>
            <Pressable style={styles.declineBtn} onPress={handleDecline}>
              <Text style={styles.declineText}>暂不同意</Text>
            </Pressable>
            <Pressable style={styles.acceptBtn} onPress={handleAccept}>
              <Text style={styles.acceptText}>同意并继续</Text>
            </Pressable>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(20, 18, 16, 0.7)",
    justifyContent: "center",
    padding: 18,
  },
  card: {
    backgroundColor: "#FAF6EE",
    borderRadius: 16,
    padding: 18,
    maxHeight: "82%",
    borderWidth: 1,
    borderColor: "#E5DEC9",
  },
  eyebrow: {
    fontSize: 11,
    color: "#A82E27",
    fontWeight: "700",
    letterSpacing: 0.8,
  },
  title: {
    fontSize: 19,
    fontWeight: "700",
    color: "#222",
    marginTop: 4,
    marginBottom: 10,
  },
  scrollArea: {
    maxHeight: 320,
    marginBottom: 14,
  },
  subTitle: {
    fontSize: 14,
    fontWeight: "700",
    color: "#222",
    marginTop: 10,
    marginBottom: 4,
  },
  paragraph: {
    fontSize: 13,
    color: "#444",
    lineHeight: 20,
  },
  linkText: {
    fontSize: 13,
    color: "#A82E27",
    fontWeight: "600",
    marginTop: 6,
    textDecorationLine: "underline",
  },
  actions: {
    flexDirection: "row",
    gap: 10,
  },
  declineBtn: {
    flex: 1,
    paddingVertical: 11,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: "#C8BFA8",
    backgroundColor: "#FFF",
    alignItems: "center",
  },
  declineText: {
    fontSize: 14,
    color: "#555",
    fontWeight: "600",
  },
  acceptBtn: {
    flex: 1.4,
    paddingVertical: 11,
    borderRadius: 10,
    backgroundColor: "#A82E27",
    alignItems: "center",
  },
  acceptText: {
    fontSize: 14,
    color: "#FFF",
    fontWeight: "700",
  },
});
