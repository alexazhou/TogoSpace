import type { RawRoomInfo } from '../types/raw';
import { normalizeAgentReadIndex, normalizeEntityI18n } from './common';
import type { RoomInfo } from '../../types';

export function normalizeRoom(room: RawRoomInfo): RoomInfo {
  const gtRoom = room.gt_room;
  const roomName = String(gtRoom?.name ?? '');
  const roomType = String(gtRoom?.type ?? 'group').toLowerCase();
  const currentTurnAgentId = Number(room.current_turn_agent_id ?? 0);

  return {
    room_id: Number(gtRoom?.id ?? 0),
    room_name: roomName,
    i18n: normalizeEntityI18n(gtRoom?.i18n),
    room_type: roomType === 'private' ? 'private' : 'group',
    state: (room.state ?? 'idle').toLowerCase(),
    need_scheduling: Boolean(room.need_scheduling),
    agents: Array.isArray(room.agents)
      ? room.agents
        .filter((agent) => agent !== null && agent !== undefined)
        .map((agent) => typeof agent === 'number' ? agent : Number(agent))
        .filter((id): id is number => Number.isFinite(id) && id !== -2)
      : [],
    tags: Array.isArray(gtRoom?.tags)
      ? gtRoom.tags.filter((tag): tag is string => typeof tag === 'string')
      : [],
    biz_id: typeof gtRoom?.biz_id === 'string' && gtRoom.biz_id.trim() ? gtRoom.biz_id : null,
    // #472：`pin_order` 是唯一的置顶真相源。非整数 / 负数一律归 null（= 未置顶），
    // 别把脏数据（如字符串 "3"）当成「已置顶在第 3 位」——那会让列表顺序莫名变化。
    pin_order: typeof gtRoom?.pin_order === 'number'
      && Number.isInteger(gtRoom.pin_order)
      && gtRoom.pin_order >= 0
      ? gtRoom.pin_order
      : null,
    current_turn_agent_id: Number.isFinite(currentTurnAgentId) && currentTurnAgentId > 0
      ? currentTurnAgentId
      : null,
    agent_read_index: normalizeAgentReadIndex(room.agent_read_index),
    // #516：未读数的服务端初值。非整数 / 负数一律归 0（脏数据不该点亮角标）。
    operator_unread: typeof room.operator_unread === 'number'
      && Number.isInteger(room.operator_unread)
      && room.operator_unread > 0
      ? room.operator_unread
      : 0,
  };
}
