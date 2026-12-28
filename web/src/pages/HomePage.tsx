import { Link } from "react-router-dom";
import { eventPages } from "../events";

export function HomePage() {
  return (
    <>
      <h1>AstroAlert</h1>
      <p>Astronomical events from NASA and the International Meteor Organization.</p>
      <ul>
        {eventPages.map(({ path, title, intro }) => (
          <li key={path}>
            <Link to={path}>{title}</Link>: {intro}
          </li>
        ))}
      </ul>
      <p>
        <Link to="/subscriptions">Subscriptions</Link>: emails about the events that interest you. They need a login.
      </p>
    </>
  );
}
