-- 序日 (XuRi) 初始已有数据导入脚本（对应安卓端 InitialData.kt 中的 5 篇日记 + 19 条待办）
-- 执行前请先运行 backend/schema.sql（或直接一并执行，本脚本已指定 USE xuri_db）
-- 使用 INSERT ... ON DUPLICATE KEY UPDATE 保证可安全重复执行

USE `xuri_db`;



-- =========================================================
-- 5. 初始假数据导入（对应安卓端 InitialData.kt）
-- =========================================================

-- 默认用户 ID（如需切换为你的账号 ID，全局替换 'default_user' 即可）
SET @default_user_id = 'user_01';

-- ---------------------------------------------------------
-- 5.1 5 篇日记
-- ---------------------------------------------------------
INSERT INTO `journals` (
  `id`, `user_id`, `title`, `content`, `image_url`,
  `mood`, `mood_tag`, `weather_tag`, `tags`, `location`,
  `created_at`, `updated_at`
) VALUES
(
  'aug4',
  @default_user_id,
  '《日记1》',
  '今天是立秋前最平静的一天。午后雷阵雨停歇后，整个院子都是青草与泥土的清冽香气。\n\n在工作台前泡了一壶高山乌龙，重温了川端康成的散文。阳光逐渐从桌面偏西，窗框投下长长的影子。忽然觉得，生活里的很多焦虑往往来自于对未来的预设，而真正能握在手中的，不过是此时此刻的热茶与微风。\n\n傍晚去街角买了刚出炉的桂花糕，甜味恰到好处。给明天写下三个心愿：早起散步、读完第二章节、按时吃晚餐。日日是好日。',
  'https://images.unsplash.com/photo-1743385779202-0ab769250aab?auto=format&fit=crop&w=800&q=80',
  '😊',
  '心情 · 欣喜愉悦',
  '☀️ 晴朗 28℃',
  JSON_ARRAY('日常', '手冲茶', '静心'),
  '书房 · 静心斋',
  '2026-08-04 17:42:00',
  '2026-08-04 17:42:00'
),
(
  'aug2',
  @default_user_id,
  '雷阵雨后的旧书肆',
  '突如其来的急雨将我带进了弄堂深处的旧书店。翻开略微泛黄的书页，潮湿的纸墨香气让人格外安心。\n\n雨滴顺着黑瓦屋檐滴滴答答地落进青石盆里，周围的喧嚣瞬间静止下来。买了一本散文选辑，雨停时，天边浮现淡淡的金红色晚霞。',
  NULL,
  '🌧️',
  '心情 · 静思慢行',
  '🌧️ 小雨 24℃',
  JSON_ARRAY('阅读', '雨天', '旧书店'),
  '思南路 · 旧书肆',
  '2026-08-02 20:10:00',
  '2026-08-02 20:10:00'
),
(
  'nov4',
  @default_user_id,
  '秋日午后的银杏树与手冲咖啡',
  '今天在街角的小店写完了企划案，阳光透过金黄的银杏叶洒在原木长桌上，烘焙耶加雪菲的柑橘香气让整个人松弛下来。文字落在线稿本上，秋日的温度刚刚好。',
  'https://images.unsplash.com/photo-1643148636637-58b3eb95cdad?auto=format&fit=crop&w=800&q=80',
  '🍂',
  '日常 · 灵感',
  '🍂 微风 19℃',
  JSON_ARRAY('日常 · 灵感', '手冲咖啡'),
  '梧桐路 · 浅野咖啡',
  '2026-11-04 15:30:00',
  '2026-11-04 15:30:00'
),
(
  'nov3',
  @default_user_id,
  '阅读笔记与随想：《日日是好日》',
  '雨天听雨，雪天观雪。不必强求所有事情都按既定轨道前行，放下焦虑的瞬间，才真正体会到茶道中“一期一会”的静谧分量。',
  NULL,
  '😊',
  '读书 · 随想',
  '☀️ 晴朗 21℃',
  JSON_ARRAY('读书 · 随想'),
  '书房 · 静心斋',
  '2026-11-03 21:40:00',
  '2026-11-03 21:40:00'
),
(
  'nov2',
  @default_user_id,
  '新的开始，晨跑与计划清单',
  '十一月的第一天，沿着河滨慢跑5公里，微凉的晨风让人格外清醒。本周核心目标：保持规律作息，完成两份季度调研报告。',
  NULL,
  '☀️',
  '晨间复盘',
  '☀️ 晴朗 17℃',
  JSON_ARRAY('晨间复盘'),
  '滨江步道',
  '2026-11-02 08:15:00',
  '2026-11-02 08:15:00'
)
ON DUPLICATE KEY UPDATE
  `title` = VALUES(`title`),
  `content` = VALUES(`content`),
  `image_url` = VALUES(`image_url`),
  `mood` = VALUES(`mood`),
  `mood_tag` = VALUES(`mood_tag`),
  `weather_tag` = VALUES(`weather_tag`),
  `tags` = VALUES(`tags`),
  `location` = VALUES(`location`),
  `updated_at` = VALUES(`updated_at`);

-- ---------------------------------------------------------
-- 5.2 19 条待办
-- ---------------------------------------------------------
INSERT INTO `todos` (
  `id`, `user_id`, `title`, `status`, `completed`,
  `time_range`, `date_label`, `category`, `priority`, `notes`,
  `custom_category_id`, `custom_category_label`, `custom_category_color_hex`,
  `is_featured`, `show_on_home`,
  `created_at`, `updated_at`
) VALUES
('todo-home-1', @default_user_id, '研读认知设计系统规范', 'pending', 0, '10:50 - 11:30', NULL, '学习', 'high', NULL, NULL, NULL, NULL, 0, 1, '2026-11-04 08:00:00', '2026-11-04 08:00:00'),
('todo-home-2', @default_user_id, '上课：人机交互设计理论', 'pending', 0, '14:00 - 15:40', NULL, '学习', 'mid', NULL, NULL, NULL, NULL, 0, 1, '2026-11-04 08:05:00', '2026-11-04 08:05:00'),
('todo-home-3', @default_user_id, '午间轻食与手冲浅烘瑰夏', 'pending', 0, '12:00 - 13:00', NULL, '生活', 'mid', NULL, NULL, NULL, NULL, 0, 1, '2026-11-04 08:10:00', '2026-11-04 08:10:00'),
('todo-1', @default_user_id, '产品体验与设计评审', 'pending', 0, '15:00 - 16:30', NULL, '工作', 'high', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:15:00', '2026-11-04 08:15:00'),
('todo-2', @default_user_id, '默写古诗词与文言文', 'pending', 0, '10:50 - 11:20', NULL, '学习', 'high', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:20:00', '2026-11-04 08:20:00'),
('todo-3', @default_user_id, '完成高等数学微积分作业', 'pending', 0, '14:00 - 15:30', NULL, '学习', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:25:00', '2026-11-04 08:25:00'),
('todo-4', @default_user_id, '午餐与手冲咖啡休息', 'pending', 0, '12:00 - 13:00', NULL, '生活', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:30:00', '2026-11-04 08:30:00'),
('todo-5', @default_user_id, '记 50 个核心雅思单词', 'completed', 1, '09:00 - 09:40', NULL, '学习', 'low', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:35:00', '2026-11-04 08:35:00'),
('todo-6', @default_user_id, '人机交互体验调研报告撰写', 'pending', 0, '09:30 - 11:30', NULL, '工作', 'high', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:40:00', '2026-11-04 08:40:00'),
('todo-7', @default_user_id, '户外慢跑与体能拉伸', 'pending', 0, '18:30 - 19:15', NULL, '生活', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:45:00', '2026-11-04 08:45:00'),
('todo-8', @default_user_id, '手帐系统功能架构复盘', 'pending', 0, '全天规划', '4月20日', '工作', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:50:00', '2026-11-04 08:50:00'),
('todo-9', @default_user_id, '书房书架与文具整理归类', 'pending', 0, '全天规划', '4月21日', '生活', 'low', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 08:55:00', '2026-11-04 08:55:00'),
('todo-done-2', @default_user_id, '晨间呼吸冥想 15 分钟', 'completed', 1, '07:30 - 07:45', NULL, '生活', 'low', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 07:30:00', '2026-11-04 07:30:00'),
('todo-done-3', @default_user_id, '听力练习与精听复盘', 'completed', 1, '08:00 - 08:40', NULL, '学习', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 07:40:00', '2026-11-04 07:40:00'),
('todo-done-4', @default_user_id, '整理书桌与手帐贴纸', 'completed', 1, '08:45 - 09:00', NULL, '生活', 'low', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 07:45:00', '2026-11-04 07:45:00'),
('todo-done-5', @default_user_id, '同步周报与设计规范文档', 'completed', 1, '09:45 - 10:15', NULL, '工作', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 07:50:00', '2026-11-04 07:50:00'),
('todo-done-6', @default_user_id, '准备手冲咖啡豆与温杯', 'completed', 1, '10:15 - 10:30', NULL, '生活', 'low', NULL, NULL, NULL, NULL, 0, 0, '2026-11-04 07:55:00', '2026-11-04 07:55:00'),
('todo-done-7', @default_user_id, '阅读《认知心理学》第三章', 'completed', 1, '昨天 20:00', NULL, '学习', 'mid', NULL, NULL, NULL, NULL, 0, 0, '2026-11-03 20:00:00', '2026-11-03 20:00:00'),
('todo-done-8', @default_user_id, '归档 10 月项目设计稿', 'completed', 1, '昨天 18:00', NULL, '工作', 'low', NULL, NULL, NULL, NULL, 0, 0, '2026-11-03 18:00:00', '2026-11-03 18:00:00')
ON DUPLICATE KEY UPDATE
  `title` = VALUES(`title`),
  `status` = VALUES(`status`),
  `completed` = VALUES(`completed`),
  `time_range` = VALUES(`time_range`),
  `date_label` = VALUES(`date_label`),
  `category` = VALUES(`category`),
  `priority` = VALUES(`priority`),
  `is_featured` = VALUES(`is_featured`),
  `show_on_home` = VALUES(`show_on_home`),
  `updated_at` = VALUES(`updated_at`);