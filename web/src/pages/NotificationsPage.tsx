import { Link } from "react-router-dom";
import { getNotifications, type Notification } from "../api";
import { Moment } from "../events";
import { Notes } from "../EventsTable";
import { LoadStatus } from "../LoadStatus";
import { PAGE_SIZE, Pager, usePage } from "../Pager";
import { formatDay } from "../time";
import { useApiData } from "../useApiData";
import { useTitle } from "../useTitle";

const STATUS: Record<Notification["status"], string> = {
  sent: "Sent",
  failed: "Not sent",
  // emailul poate sa fi plecat: doar rezultatul nu a fost salvat
  pending: "Result unknown",
};

const NOTES = [
  '"Not sent" emails are not sent again.',
  '"Result unknown" means that the result was not recorded, so the email may or may not have been sent.',
  "The event is shown with its current name and date, which can differ from those in the email.",
  "Deleting a subscription also deletes its notifications.",
];

export function NotificationsPage() {
  useTitle("Notifications");
  const page = usePage();
  const { result, shown, reload } = useApiData(String(page), (token, signal) =>
    getNotifications(token, PAGE_SIZE, (page - 1) * PAGE_SIZE, signal),
  );

  return (
    <>
      <h1>Notifications</h1>
      <p>The emails about your subscriptions, newest first.</p>
      <LoadStatus result={result} onRetry={reload} />
      {shown?.total_notifications === 0 && <p>You have no notifications yet.</p>}
      {shown !== null && shown.notifications.length > 0 && (
        <div
          className="table"
          role="region"
          aria-label="Notifications"
          tabIndex={0}
          aria-busy={result.status === "loading"}
        >
          <table>
            <thead>
              <tr>
                <th scope="col">Event</th>
                <th scope="col">Event date</th>
                <th scope="col">Email</th>
                <th scope="col">Time</th>
                <th scope="col">Subscription</th>
              </tr>
            </thead>
            <tbody>
              {shown.notifications.map(({ id, subscription_id, status, created_at, sent_at, event }) => (
                <tr key={id}>
                  <th scope="row">{event.name}</th>
                  <td>{formatDay(event.event_date)}</td>
                  <td>{STATUS[status] ?? status}</td>
                  <td>
                    <Moment value={sent_at ?? created_at} />
                  </td>
                  <td>
                    <Link to={`/subscriptions/${subscription_id}`}>#{subscription_id}</Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {shown !== null && <Pager page={page} total={shown.total_notifications} />}
      {shown !== null && shown.notifications.length > 0 && <Notes notes={NOTES} />}
    </>
  );
}
