-- 序日 (XuRi) MySQL 8.0 / 5.7+ 初始化建表脚本
-- 注：FastAPI 启动时也会通过 SQLAlchemy Base.metadata.create_all 自动建表；
-- 若您希望在 Navicat / DataGrip / PyCharm Database 中手动建表，可直接执行本脚本。
-- =========================================================
-- 序日 (XuRi) 完整 MySQL 建库建表 + 初始假数据导入
-- MySQL 8.x / utf8mb4
-- 执行方式：mysql -u root -p < schema.sql
-- =========================================================
CREATE DATABASE IF NOT EXISTS `XuRi_db`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE `XuRi_db`;

-- =========================================================
-- 1. 待办表 todos
-- =========================================================
CREATE TABLE IF NOT EXISTS `todos` (
  `id` VARCHAR(64) NOT NULL,
  `user_id` VARCHAR(64) NOT NULL,
  `title` VARCHAR(255) NOT NULL DEFAULT '',
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `completed` TINYINT(1) NOT NULL DEFAULT 0,
  `time_range` VARCHAR(64) NULL DEFAULT '全天规划',
  `date_label` VARCHAR(64) NULL,
  `todo_date` DATE NULL,
  `start_at` DATETIME NULL,
  `end_at` DATETIME NULL,
  `all_day` TINYINT(1) NOT NULL DEFAULT 0,
  `category` VARCHAR(64) NULL DEFAULT '其他',
  `priority` VARCHAR(16) NULL DEFAULT 'mid',
  `notes` TEXT NULL,
  `location` VARCHAR(255) NULL,
  `custom_category_id` VARCHAR(64) NULL,
  `custom_category_label` VARCHAR(128) NULL,
  `custom_category_color_hex` BIGINT NULL,
  `is_featured` TINYINT(1) NOT NULL DEFAULT 0,
  `show_on_home` TINYINT(1) NOT NULL DEFAULT 0,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `idx_todos_user_created` (`user_id`, `created_at`),
  KEY `idx_todos_user_status` (`user_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- =========================================================
-- 2. 日记表 journals
-- =========================================================
CREATE TABLE IF NOT EXISTS `journals` (
  `id` VARCHAR(64) NOT NULL,
  `user_id` VARCHAR(64) NOT NULL,

  `title` VARCHAR(255) NOT NULL DEFAULT '',
  `content` TEXT NOT NULL,

  `image_url` VARCHAR(1024) NULL,
  `mood` VARCHAR(32) NULL DEFAULT '😊',
  `mood_tag` VARCHAR(128) NULL DEFAULT '心情 · 宁静专注',
  `weather_tag` VARCHAR(128) NULL,
  `tags` JSON NULL,
  `location` VARCHAR(255) NULL,

  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  KEY `idx_journals_user_created` (`user_id`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- =========================================================
-- 3. 聊天会话表 chat_sessions
-- =========================================================
CREATE TABLE IF NOT EXISTS `chat_sessions` (
  `id` VARCHAR(64) NOT NULL,                 -- 即 session_id
  `user_id` VARCHAR(64) NOT NULL,

  `title` VARCHAR(255) NOT NULL DEFAULT '新的手账对话',
  `last_message_preview` VARCHAR(255) NULL,
  `message_count` INT NOT NULL DEFAULT 0,
  `status` VARCHAR(16) NOT NULL DEFAULT 'active',

  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  KEY `idx_chat_sessions_user_updated` (`user_id`, `updated_at`),
  KEY `idx_chat_sessions_user_status` (`user_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- =========================================================
-- 4. 聊天消息表 chat_messages
-- =========================================================
CREATE TABLE IF NOT EXISTS `chat_messages` (
  `id` VARCHAR(64) NOT NULL,
  `session_id` VARCHAR(64) NOT NULL,
  `user_id` VARCHAR(64) NOT NULL,

  `role` VARCHAR(16) NOT NULL,              -- user / assistant / system
  `text` TEXT NOT NULL,

  `client_msg_id` VARCHAR(64) NULL,
  `suggested_todo` JSON NULL,
  `suggested_journal` JSON NULL,

  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  KEY `idx_chat_messages_session_created` (`session_id`, `created_at`),
  KEY `idx_chat_messages_user_created` (`user_id`, `created_at`),
  UNIQUE KEY `uk_chat_messages_client` (`session_id`, `client_msg_id`),
  CONSTRAINT `fk_chat_messages_session`
    FOREIGN KEY (`session_id`) REFERENCES `chat_sessions`(`id`)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- =========================================================
-- 5. 用户跨会话长期记忆表 user_memories
-- =========================================================
CREATE TABLE IF NOT EXISTS `user_memories` (
  `id` VARCHAR(64) NOT NULL,
  `user_id` VARCHAR(128) NOT NULL,
  `session_id` VARCHAR(64) NULL,
  `memory_type` VARCHAR(32) NOT NULL DEFAULT 'fact',
  `fact_key` VARCHAR(64) NULL,
  `content` TEXT NOT NULL,
  `source_role` VARCHAR(16) NOT NULL DEFAULT 'user',
  `importance` INT NOT NULL DEFAULT 5,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),

  PRIMARY KEY (`id`),
  KEY `idx_user_memories_user_updated` (`user_id`, `updated_at`),
  KEY `idx_user_memories_user_type` (`user_id`, `memory_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
