import type { User } from "../types";

interface Props {
  user: User;
  onLogout: () => void;
}

export default function Header({ user, onLogout }: Props) {
  const [full, short] = user.role === "load_provider" ? ["Load Provider", "Loads"] : ["Vehicle Provider", "Trucks"];

  return (
    <header className="app-header">
      <div className="header-brand">
        <h1>TruckMatch</h1>
      </div>
      <div className="header-user">
        <span className="user-name">{user.name}</span>
        {user.company && <span className="user-company">{user.company}</span>}
        <span className={`role-badge ${user.role}`}><span className="role-full">{full}</span><span className="role-short">{short}</span></span>
        <button className="logout-btn" onClick={onLogout}>Logout</button>
      </div>
    </header>
  );
}
