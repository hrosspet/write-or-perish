// The file of the live call's page: fetched when the page is opened, and
// ahead of that by the Voice page while it offers "Start a call", so that
// the call begins at the press.
const loadCallPage = () => import('../pages/CallPage');

export default loadCallPage;
