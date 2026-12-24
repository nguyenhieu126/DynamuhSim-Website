/** Vietnamese wording for values and messages that arrive in English from the server or the robot. */
export const roleLabel: Record<string, string> = { ADMIN: "Quản trị viên", OPERATOR: "Người vận hành", VIEWER: "Người xem" };
export const accountStatusLabel: Record<string, string> = { ACTIVE: "Hoạt động", PENDING: "Chờ xác minh", DISABLED: "Đã khóa" };
export const severityLabel: Record<string, string> = {
  SUCCESS: "Thành công", INFO: "Thông tin", WARNING: "Cảnh báo", ERROR: "Lỗi", CRITICAL: "Nghiêm trọng",
};
export const riskLabel: Record<string, string> = { High: "Cao", Medium: "Trung bình", Low: "Thấp" };
export const sensorStateLabel: Record<string, string> = {
  LIVE: "Trực tiếp", STALE: "Dữ liệu cũ", UNAVAILABLE: "Chưa có", FAULT: "Lỗi",
};
export const objectLabel = (label: string) => ({ person: "Người", object: "Vật thể" } as Record<string, string>)[label.toLowerCase()] ?? label;

const sensorReasons: Record<string, string> = {
  OK: "Tốt", "Stale data": "Dữ liệu cũ", "No data received": "Chưa nhận dữ liệu",
  "ROS telemetry loop stalled": "Luồng dữ liệu ROS bị dừng", "IMU not initialized": "IMU chưa khởi tạo",
  "Encoder unavailable or uncalibrated": "Encoder chưa sẵn sàng hoặc chưa hiệu chỉnh",
  "Fresh map → base_link transform unavailable": "Chưa có vị trí robot trên bản đồ",
};
/** Unknown reasons keep their technical text: it is what helps on the robot side. */
export const sensorReason = (reason: string) => sensorReasons[reason] ?? reason;

const apiMessages: Record<string, string> = {
  "Email or password is incorrect, or the account is unavailable.": "Email hoặc mật khẩu không đúng, hoặc tài khoản không dùng được.",
  "Sign in is required.": "Bạn cần đăng nhập.",
  "Your session has expired or is no longer valid.": "Phiên đăng nhập đã hết hạn.",
  "Authentication service is unavailable. Please retry.": "Dịch vụ đăng nhập chưa sẵn sàng. Hãy thử lại.",
  "Sign out could not be completed. Please retry.": "Không đăng xuất được. Hãy thử lại.",
  "Untrusted or missing request origin.": "Địa chỉ trang web này chưa được máy chủ cho phép (PBL6_CORS_ORIGINS).",
  "Administrator access is required.": "Cần quyền quản trị viên.",
  "Your administrator session is no longer valid. Sign in again.": "Phiên quản trị không còn hiệu lực. Hãy đăng nhập lại.",
  "User management is unavailable. Please retry.": "Chưa tải được danh sách người dùng. Hãy thử lại.",
  "User not found.": "Không tìm thấy người dùng.",
  "An account with this email already exists.": "Email này đã có tài khoản.",
  "You cannot disable your own account or remove your Admin role.": "Bạn không thể khóa tài khoản hoặc bỏ quyền quản trị của chính mình.",
  "At least one active Administrator is required.": "Phải còn ít nhất một quản trị viên hoạt động.",
  "Enter a full name.": "Hãy nhập họ tên.",
  "Check your registration details.": "Hãy kiểm tra lại thông tin đăng ký.",
  "Verification email is unavailable. Please retry.": "Chưa gửi được email xác minh. Hãy thử lại.",
  "Unable to send verification code. Please retry.": "Chưa gửi được mã xác minh. Hãy thử lại.",
  "Please try again later.": "Hãy thử lại sau.",
  "Wait before requesting another code.": "Hãy chờ một chút trước khi yêu cầu mã mới.",
  "This account cannot modify system settings.": "Tài khoản này không được đổi cài đặt hệ thống.",
  "Live settings locked: no verified hardware settings adapter": "Chưa thể đổi cài đặt phần cứng từ trang web.",
  "Settings locked while motion state is moving or unknown": "Không đổi được cài đặt khi robot đang chạy hoặc chưa rõ trạng thái.",
  "Stored demo settings are invalid or unreadable; file preserved": "Không đọc được file cài đặt trên máy chủ.",
  "Unable to persist demo settings": "Máy chủ không lưu được cài đặt.",
  "A place with this name already exists on this map.": "Đã có điểm trùng tên trên bản đồ này.",
  "Place not found.": "Điểm này đã bị xóa.",
  "Too many saved places.": "Đã lưu quá nhiều điểm. Hãy xóa bớt.",
  "Saved places are unavailable.": "Máy chủ chưa đọc được danh sách điểm đã lưu.",
  "This account cannot change saved places.": "Tài khoản này không được sửa điểm đã lưu.",
};
/** Server text in Vietnamese. Unknown text goes to the console, never to the operator in English. */
export function apiMessage(detail: unknown, fallback: string): string {
  if (typeof detail !== "string") return fallback;
  if (!apiMessages[detail]) console.warn("Server message:", detail);
  return apiMessages[detail] ?? fallback;
}
/** Our own errors already read well; browser errors ("Failed to fetch") do not. */
export const errorText = (failure: unknown, fallback: string) =>
  failure instanceof Error && failure.name === "Error" ? failure.message : fallback;
