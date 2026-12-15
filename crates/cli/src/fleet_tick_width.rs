use openwiz_core::fleet::model::Number;
use serde::Serialize;

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct WidthCollision {
    pub path: String,
    pub tickets: Vec<Number>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Width {
    pub startable: u64,
    pub total: u64,
    pub share: f64,
    pub collisions: Vec<WidthCollision>,
}

pub fn preview(_world: &super::graph::World) -> Option<Width> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn empty_width_preview_omits_width_key() {
        let before = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        let mut doc = before.clone();
        super::super::attach_preview_fields(
            &mut doc,
            super::super::leases::Preview::default(),
            None,
        )
        .unwrap();
        assert_eq!(doc, before);
    }

    #[test]
    fn populated_width_serializes_with_contract_names_and_rejects_non_finite_share() {
        let width = Width {
            startable: 2,
            total: 3,
            share: 0.6667,
            collisions: vec![WidthCollision {
                path: "crates/cli/src/fleet_tick.rs".into(),
                tickets: vec![Number::new(961).unwrap(), Number::new(962).unwrap()],
            }],
        };
        let mut doc = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        super::super::attach_preview_fields(
            &mut doc,
            super::super::leases::Preview::default(),
            Some(width),
        )
        .unwrap();
        assert_eq!(
            doc["width"],
            json!({
                "startable": 2,
                "total": 3,
                "share": 0.6667,
                "collisions": [{"path": "crates/cli/src/fleet_tick.rs", "tickets": [961, 962]}]
            })
        );

        let before = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        let mut failed = before.clone();
        let bad_width = Width {
            startable: 1,
            total: 1,
            share: f64::NAN,
            collisions: vec![],
        };
        assert!(
            super::super::attach_preview_fields(
                &mut failed,
                super::super::leases::Preview::default(),
                Some(bad_width),
            )
            .is_err()
        );
        assert_eq!(failed, before);
    }
}
