use openwiz_core::fleet::model::Number;
use serde::Serialize;

#[allow(
    dead_code,
    reason = "seam variants constructed by v0.1.5 K1 lease preview"
)]
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum LeaseKind {
    Bot,
    Human,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Lease {
    pub ticket: Number,
    pub pr: Option<Number>,
    pub builder_login: String,
    pub kind: LeaseKind,
    pub last_beat_at: u64,
    pub expires_at: u64,
}

#[allow(
    dead_code,
    reason = "seam variants constructed by v0.1.5 K1 lease preview"
)]
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum ReapAction {
    CommentClose,
    Requeue,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct ReapEntry {
    pub pr: Number,
    pub reason: String,
    pub action: ReapAction,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Preview {
    pub leases: Vec<Lease>,
    pub reap: Vec<ReapEntry>,
}

pub fn preview(_world: &super::graph::World, _now: u64) -> Preview {
    Preview::default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn empty_lease_preview_leaves_envelope_unchanged() {
        let before = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        let mut doc = before.clone();
        super::super::attach_preview_fields(&mut doc, Preview::default(), None).unwrap();
        assert_eq!(doc, before);
    }

    #[test]
    fn populated_leases_and_reap_serialize_with_contract_names() {
        let preview = Preview {
            leases: vec![
                Lease {
                    ticket: Number::new(961).unwrap(),
                    pr: Some(Number::new(1961).unwrap()),
                    builder_login: "syn-bot[bot]".into(),
                    kind: LeaseKind::Bot,
                    last_beat_at: 1_793_399_700_000,
                    expires_at: 1_793_400_600_000,
                },
                Lease {
                    ticket: Number::new(962).unwrap(),
                    pr: None,
                    builder_login: "syn-human".into(),
                    kind: LeaseKind::Human,
                    last_beat_at: 1_793_399_800_000,
                    expires_at: 1_793_401_600_000,
                },
            ],
            reap: vec![
                ReapEntry {
                    pr: Number::new(1963).unwrap(),
                    reason: "lease expired".into(),
                    action: ReapAction::CommentClose,
                },
                ReapEntry {
                    pr: Number::new(1964).unwrap(),
                    reason: "builder stopped".into(),
                    action: ReapAction::Requeue,
                },
            ],
        };
        let mut doc = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        super::super::attach_preview_fields(&mut doc, preview.clone(), None).unwrap();
        assert_eq!(doc["leases"][0]["kind"], "bot");
        assert_eq!(doc["leases"][0]["pr"], 1961);
        assert_eq!(doc["leases"][1]["kind"], "human");
        assert_eq!(doc["leases"][1]["pr"], serde_json::Value::Null);
        assert_eq!(doc["reap"][0]["action"], "comment-close");
        assert_eq!(doc["reap"][1]["action"], "requeue");

        let mut not_object = json!([]);
        assert!(super::super::attach_preview_fields(&mut not_object, preview, None).is_err());
        assert_eq!(not_object, json!([]));
    }
}
