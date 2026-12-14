import React, { useState } from "react";
import { View } from "react-native";
import { useRobot } from "../../contexts/RobotContext";
import { useTheme } from "../../contexts/ThemeContext";
import { Label, Row, SectionCard, Segments } from "../common/UI";
export function EventTimeline({
  filterable = false,
}: {
  filterable?: boolean;
}) {
  const events = useRobot().snapshot?.events ?? [];
  const { colors } = useTheme();
  const [filter, setFilter] = useState("All");
  return (
    <SectionCard
      title={filterable ? "AI Events Timeline" : "Recent Alerts & Events"}
      icon="notifications-outline"
    >
      {filterable && (
        <Segments
          options={["All", "Warnings", "Critical"]}
          value={filter}
          onChange={setFilter}
        />
      )}
      {!events.length && <Label muted>No recent events.</Label>}
      {events
        .filter(
          (e) =>
            filter === "All" ||
            e.level === (filter === "Critical" ? "critical" : "warning"),
        )
        .map((e) => (
          <View
            key={e.id}
            style={{
              borderLeftWidth: 3,
              borderColor:
                colors[
                  e.level === "critical"
                    ? "red"
                    : e.level === "warning"
                      ? "amber"
                      : "cyan"
                ],
              paddingLeft: 10,
              paddingVertical: 9,
              marginTop: 8,
            }}
          >
            <Row
              style={{
                justifyContent: "space-between",
                alignItems: "flex-start",
              }}
            >
              <Label bold size={12} style={{ flex: 1 }}>
                {e.title}
              </Label>
              <Label mono muted size={10}>
                {e.time}
              </Label>
            </Row>
            <Label size={11} muted>
              {e.detail}
            </Label>
          </View>
        ))}
    </SectionCard>
  );
}
