import { createBrowserRouter, RouterProvider } from "react-router-dom";
import { ProtectedApp, RequireAdmin } from "./components/auth/RequireAuth";
import Dashboard from "./pages/Dashboard";
import ManualControl from "./pages/ManualControl";
import MappingNavigation from "./pages/MappingNavigation";
import AIMonitoring from "./pages/AIMonitoring";
import SensorsTelemetry from "./pages/SensorsTelemetry";
import Settings from "./pages/Settings";
import Login from "./pages/Login";
import { Register, VerifyEmail, ForgotPassword, ResetPassword } from "./pages/AuthPages";
import ManageUsers from "./pages/ManageUsers";
import { Button, Empty } from "./components/common/UI";
const router = createBrowserRouter([
  { path: "/login", element: <Login /> },
  { path: "/register", element: <Register /> },
  { path: "/verify-email", element: <VerifyEmail /> },
  { path: "/forgot-password", element: <ForgotPassword /> },
  { path: "/reset-password", element: <ResetPassword /> },
  {
    element: <ProtectedApp />,
    children: [
      { path: "/", element: <Dashboard /> },
      { path: "/manual-control", element: <ManualControl /> },
      { path: "/mapping-navigation", element: <MappingNavigation /> },
      { path: "/ai-monitoring", element: <AIMonitoring /> },
      { path: "/sensors-telemetry", element: <SensorsTelemetry /> },
      { path: "/manage-users", element: <RequireAdmin><ManageUsers /></RequireAdmin> },
      { path: "/settings", element: <Settings /> },
      {
        path: "*",
        element: (
          <>
            <Empty
              title="Không tìm thấy trang"
              detail="Hãy chọn một trang trong menu."
            />
            <Button onClick={() => window.location.assign("/")}>
              Về Tổng quan
            </Button>
          </>
        ),
      },
    ],
  },
]);
export default function App() {
  return <RouterProvider router={router} />;
}
