import React, { useState } from "react";
import { Modal, Pressable, StyleSheet, Text, View } from "react-native";

type Props = {
  visible: boolean;
  landmarkName: string;
  workTitle: string;
  address: string;
  latitude?: number | null;
  longitude?: number | null;
  onClose: () => void;
};

/**
 * 「名场面」实景同框取景器与山河印迹明信片预览组件。
 */
export function FrameCompareModal({
  visible,
  landmarkName,
  workTitle,
  address,
  latitude,
  longitude,
  onClose,
}: Props) {
  const [opacityMode, setOpacityMode] = useState<"low" | "mid" | "high">("mid");
  const coordText =
    latitude != null && longitude != null
      ? `${latitude.toFixed(4)}°N, ${longitude.toFixed(4)}°E`
      : "经纬度待定位";

  return (
    <Modal visible={visible} animationType="slide" transparent onRequestClose={onClose}>
      <View style={styles.backdrop}>
        <View style={styles.card}>
          <Text style={styles.eyebrow}>WORLDMARK · 实景同框参考框</Text>
          <Text style={styles.title}>{landmarkName}</Text>
          <Text style={styles.subtitle}>《{workTitle}》 · {address}</Text>

          <View style={styles.frameBox}>
            <View
              style={[
                styles.guideOverlay,
                opacityMode === "low" && { opacity: 0.25 },
                opacityMode === "mid" && { opacity: 0.55 },
                opacityMode === "high" && { opacity: 0.85 },
              ]}
            >
              <Text style={styles.guideHint}>[ 经典画面三分构图参考框 ]</Text>
              <Text style={styles.guideSub}>对准建筑主体轮廓，避开正午顶光拍摄最佳</Text>
            </View>
            <View style={styles.sealCorner}>
              <Text style={styles.sealText}>印</Text>
            </View>
            <Text style={styles.watermark}>山河印迹 · {coordText}</Text>
          </View>

          <View style={styles.row}>
            {(["low", "mid", "high"] as const).map((mode) => (
              <Pressable
                key={mode}
                style={[styles.chip, opacityMode === mode && styles.chipActive]}
                onPress={() => setOpacityMode(mode)}
              >
                <Text style={[styles.chipText, opacityMode === mode && styles.chipTextActive]}>
                  {mode === "low" ? "轻参考" : mode === "mid" ? "标准构图" : "强对比"}
                </Text>
              </Pressable>
            ))}
          </View>

          <Pressable style={styles.closeBtn} onPress={onClose}>
            <Text style={styles.closeBtnText}>完成预览</Text>
          </Pressable>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, backgroundColor: "rgba(20,18,16,0.65)", justifyContent: "center", padding: 18 },
  card: { backgroundColor: "#FAF6EE", borderRadius: 16, padding: 18 },
  eyebrow: { fontSize: 11, color: "#A82E27", fontWeight: "700", letterSpacing: 1 },
  title: { fontSize: 22, fontWeight: "700", color: "#222", marginTop: 4 },
  subtitle: { fontSize: 13, color: "#666", marginTop: 2, marginBottom: 12 },
  frameBox: {
    height: 220,
    borderRadius: 12,
    borderWidth: 2,
    borderColor: "#C8BFA8",
    backgroundColor: "#26231F",
    justifyContent: "center",
    alignItems: "center",
    padding: 14,
  },
  guideOverlay: {
    borderWidth: 1,
    borderStyle: "dashed",
    borderColor: "#FAF6EE",
    padding: 18,
    borderRadius: 8,
    alignItems: "center",
  },
  guideHint: { color: "#FAF6EE", fontWeight: "700", fontSize: 14 },
  guideSub: { color: "#DDD5C6", fontSize: 12, marginTop: 6, textAlign: "center" },
  sealCorner: {
    position: "absolute",
    top: 12,
    right: 12,
    width: 30,
    height: 30,
    borderRadius: 4,
    backgroundColor: "#A82E27",
    alignItems: "center",
    justifyContent: "center",
  },
  sealText: { color: "#FFF", fontWeight: "700", fontSize: 15 },
  watermark: { position: "absolute", bottom: 10, left: 12, color: "#E6DFD1", fontSize: 11 },
  row: { flexDirection: "row", gap: 8, marginTop: 14, justifyContent: "center" },
  chip: { paddingVertical: 6, paddingHorizontal: 12, borderRadius: 16, borderWidth: 1, borderColor: "#C8BFA8" },
  chipActive: { backgroundColor: "#A82E27", borderColor: "#A82E27" },
  chipText: { fontSize: 12, color: "#444" },
  chipTextActive: { color: "#FFF", fontWeight: "600" },
  closeBtn: { marginTop: 16, backgroundColor: "#222", paddingVertical: 11, borderRadius: 10, alignItems: "center" },
  closeBtnText: { color: "#FAF6EE", fontWeight: "600", fontSize: 14 },
});
