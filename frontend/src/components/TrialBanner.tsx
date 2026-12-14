import type { TrialInfo } from "../types";

interface Props {
  trial: TrialInfo;
}

export default function TrialBanner({ trial }: Props) {
  if (trial.active && trial.days_remaining > 14) return null;

  if (!trial.active) {
    return (
      <div className="trial-banner expired">
        Your free trial has expired. Contact us to upgrade and continue using TruckMatch.
      </div>
    );
  }

  return (
    <div className="trial-banner warning">
      {trial.days_remaining} days remaining in your free trial.
    </div>
  );
}
