import { robotImages } from './robotImages'
import { robotModels } from './robotModels'

export type RobotProduct = {
  id: string
  image: string
  modelUrl: string
  name: string
  subtitle: string
  description: string
  stat: string
  accent: string
  features: string[]
  scene: string
  floor: string
  care: string
  heroIndex: number
  referencePriceCny: number
  featured?: boolean
  guide?: {
    pick: [title: string, detail: string]
    use: string
    maintenance: string
  }
}

// Suggested CNY figures: original six from data/catalog/zenmop_robot_catalog.md;
// new three from the suggested-retail table in ZENMOP-Guide.docx V1.0.
// The customer-service recommendation scope is intentionally separate from the storefront.
export const recommendationProducts: RobotProduct[] = [
  {
    id: 's8-luna', referencePriceCny: 2999, image: robotImages['s8-luna'].src, modelUrl: robotModels['s8-luna'], name: 'S8 皓月', subtitle: '夜间清扫与集尘',
    description: '希望少些清扫声、少几次手动倒灰？这款把静音运行、激光导航、自动集尘和拖布热风烘干放在一起。', stat: '自动集尘', accent: '#d9b07a',
    features: ['静音运行', '激光导航', '自动集尘', '拖布热风烘干'], scene: '夜间清洁、婴幼儿家庭', floor: '日常清扫区域', care: '减少维护频率', heroIndex: 0, featured: true,
  },
  {
    id: 'x9-obsidian', referencePriceCny: 4299, image: robotImages['x9-obsidian'].src, modelUrl: robotModels['x9-obsidian'], name: 'X9 曜石', subtitle: '全屋导航旗舰',
    description: '全屋激光建图、双旋拖布、地毯识别、自动上下水接口，适合多房间的大户型家庭。', stat: '多房间建图', accent: '#7ec5d7',
    features: ['全屋激光建图', '双旋拖布', '地毯识别', '自动上下水接口'], scene: '多房间、养宠家庭', floor: '地毯与其他清扫区域', care: '大户型高频深度清洁', heroIndex: 1, featured: true,
  },
  {
    id: 'm6-terra', referencePriceCny: 2499, image: robotImages['m6-terra'].src, modelUrl: robotModels['m6-terra'], name: 'M6 霞陶', subtitle: '地面精细护理',
    description: '高扭矩滚刷、可调水量、木地板保护、分区清洁，适合混合地面。', stat: '可调水量', accent: '#c9825d',
    features: ['高扭矩滚刷', '可调水量', '木地板保护', '分区清洁'], scene: '混合地面、重视地面护理的家庭', floor: '木地板和瓷砖', care: '按区域选择设置，具体以控制端为准', heroIndex: 2, featured: true,
  },
  {
    id: 's8-air', referencePriceCny: 1999, image: robotImages['s8-air'].src, modelUrl: robotModels['s8-air'], name: 'S8 Air', subtitle: '小户型轻量方案',
    description: '机身轻薄、支持基础扫拖、边角清洁优化，适合小户型和租住空间。', stat: '轻薄扫拖', accent: '#b9996d',
    features: ['轻薄机身', '基础扫拖', '边角清洁优化'], scene: '小户型、租住空间', floor: '小面积日常清扫区域', care: '日常维护与边角清扫', heroIndex: 0,
  },
  {
    id: 'x9-edge', referencePriceCny: 3599, image: robotImages['x9-edge'].src, modelUrl: robotModels['x9-edge'], name: 'X9 Edge', subtitle: '边角强化清洁',
    description: '贴边清洁、障碍物避让、强吸力和地毯增压，适合复杂家具布局。', stat: '贴边清洁', accent: '#679fb1',
    features: ['贴边清洁', '障碍物避让', '强吸力', '地毯增压'], scene: '家具密集、边角积灰、养宠家庭', floor: '地毯和硬地面', care: '贴边清洁与地毯增压', heroIndex: 1,
  },
  {
    id: 'm6-mini', referencePriceCny: 1599, image: robotImages['m6-mini'].src, modelUrl: robotModels['m6-mini'], name: 'M6 Mini', subtitle: '公寓轻巧扫拖',
    description: '紧凑机身、低噪扫拖和定时任务，适合单身公寓和卧室清洁。', stat: '定时扫拖', accent: '#ad7057',
    features: ['紧凑机身', '低噪扫拖', '定时任务'], scene: '单身公寓和卧室', floor: '小面积日常清扫区域', care: '低噪扫拖与定时清洁', heroIndex: 2,
  },
]

const modelAssets = (id: string) => ({
  image: '/models/posters/' + id + '.png',
  modelUrl: '/models/' + id + '.glb',
})

export const products: RobotProduct[] = [
  ...recommendationProducts,
  {
    id: 's8-echo', referencePriceCny: 699, ...modelAssets('s8-echo'), name: 'S8 回声', subtitle: '单房间按键干扫',
    description: '凸起大键控制开始和暂停，凹面小键请求回座。日常干扫用实体键操作；首次设置是否需要手机暂未确认。',
    stat: '双实体按键', accent: '#899982', features: ['凸面启停键', '凹面回座键', '半月充电座'],
    scene: '卧室、书房等单个房间的日常干扫', floor: '干燥平整的硬质地面', care: '浮灰与干燥碎屑', heroIndex: 0,
    guide: {
      pick: ['单房间日常干扫', '双按键用凸凹手感区分功能。它不是湿拖机，不把它当成跨房间自动清洁方案。'],
      use: '先收走地上的线材和小物，再按凸起大键开始或暂停。结束时可用凹面回座键请求回座，保持半月充电座前方通道畅通。',
      maintenance: '离座并完全关机，等轮刷停稳后，再进行外部干式清洁和手动清空尘盒。暂停不等于关机。半月座仅充电，不会自动倒灰。',
    },
  },
  {
    id: 'x9-comb', referencePriceCny: 999, ...modelAssets('x9-comb'), name: 'X9 梳影', subtitle: '毛发清扫与滚刷维护',
    description: '把毛发清扫和扫后清理放在一起设计：底部分段胶刷具备可拆端盖，方便查看刷端是否缠毛。',
    stat: '分段胶刷', accent: '#6d828b', features: ['毛发干扫', '分段胶刷', '可拆刷端盖'],
    scene: '掉发较多或宠物换毛时的日常干扫', floor: '干燥平整的硬质地面', care: '毛发、浮灰及刷端维护', heroIndex: 1,
    guide: {
      pick: ['毛发多，先看刷端维护', '分段胶刷和可拆端盖有助于清理，但仍可能缠绕；也不提供湿拖或自动倒灰。'],
      use: '用在干燥平整的硬质地面，先收走线材和易缠物。较长毛发和线状物仍可能缠绕，不要让设备继续强行运转。',
      maintenance: '离座、完全关机并确认轮刷停稳后，可从底部查看可见缠毛；启盖和取刷须先确认对应版本的操作说明；不要把可拆刷端盖当成拆卸电机或电池的入口。',
    },
  },
  {
    id: 'm6-spot', referencePriceCny: 399, ...modelAssets('m6-spot'), name: 'M6 方糖', subtitle: '人在场的短程点扫',
    description: '用方形点扫键清理餐椅旁、门口的干碎屑。清扫范围只是一小块，完成后由人取回。',
    stat: '短程点扫', accent: '#c68b68', features: ['方形点扫键', '短程局部清洁', '无主滚刷吸口'],
    scene: '餐椅旁或门口一小块区域的饭后与进门清洁', floor: '干燥平整的硬质地面', care: '面包屑、干燥颗粒和浮灰', heroIndex: 2,
    guide: {
      pick: ['只清扫眼前的一小块', '人在场时使用，结束后由人取回。不代替全屋清扫，不处理湿黏污物，也不自动倒灰。'],
      use: '把机器放到干燥碎屑附近，确认旁边没有线材、易碎小物或液体，再按方形点扫键。人在场留意清扫，完全停止后取回。',
      maintenance: '确认已停止且安全后手动清空尘盒，查看直吸口是否堵塞。底部没有主滚刷，不需要套用滚刷拆洗步骤。',
    },
  },
]

export function isRecommendationProduct(id: string) {
  return recommendationProducts.some(product => product.id === id)
}

// Storefront feature explanations; no assumption about the helpdesk index.
// No service instructions, fit guarantees or fabricated performance figures.
export const featureGuide: Record<string, [use: string, limit: string]> = {
  '静音运行': ['家人休息时，更在意日常清扫的声音。', '静音不等于无声，集尘和烘干的声音要分开确认。'],
  '激光导航': ['让机器人根据周围环境判断位置，安排清扫路线。', '导航不保证识别地上的每根细线，清扫前请收起电线。'],
  '自动集尘': ['把机内收集的灰尘转移到集尘装置，少几次手动倒灰。', '集尘装置仍要清理，不能替代滤网和滚刷的日常维护。'],
  '拖布热风烘干': ['用热风帮助拖布干燥，减少清洁后手动晾晒的麻烦。', '烘干不等于清洗或消毒，烘干时长需另行确认。'],
  '轻薄机身': ['家具底部空间有限时，优先比较机身高度。', '清扫前对照床底最低点与机身最高点。'],
  '基础扫拖': ['在允许湿拖的地面，兼顾扫除浮灰和日常擦拭。', '不能把扫拖功能当作吸水功能。'],
  '边角清洁优化': ['重点关注踢脚线附近容易堆积的薄灰。', '墙角、细缝仍可能需要手动补扫。'],
  '全屋激光建图': ['多房间清洁时，用地图区分相连的清扫区域。', '关着门的房间不能进入，不要把建图理解成可跨楼层清扫。'],
  '双旋拖布': ['两块拖布旋转擦拭，适合可湿拖区域的日常脚印。', '顽固污渍可能仍需单独处理。'],
  '地毯识别': ['让机器区分地毯和硬地面。', '识别地毯不代表一定能抬起拖布，清扫前先确认地毯策略。'],
  '自动上下水接口': ['家里有合适的进排水条件时，可进一步考虑自动换水方案。', '有接口不等于已包含安装套件，先确认现场条件和清单。'],
  '贴边清洁': ['处理沿墙、柜脚和家具边缘积累的灰尘。', '机身进不去的窄缝，仍需要手动清理。'],
  '障碍物避让': ['家具较多时，避障功能帮助机器人绕开行进路线上的障碍。', '不能保证避开所有物品。清扫前收好电线和易碎小件。'],
  '强吸力': ['对地面干燥碎屑、浮灰这类需要吸入的垃圾更有针对性。', '吸力不等于防缠绕，毛发多时仍需检查滚刷。'],
  '地毯增压': ['针对地毯区域增加吸力，帮助带走藏在表面的灰尘。', '增压是吸尘能力，不表示支持湿洗地毯。'],
  '高扭矩滚刷': ['滚刷转动帮助带起地面颗粒，再由吸口收集。', '滚刷仍可能缠毛，不要仅凭扭矩判断防缠能力。'],
  '可调水量': ['结合地板养护要求，为可湿拖区域选择合适水量。', '低水量也属于湿拖，怕水的地板需按地材说明处理。'],
  '木地板保护': ['木地板较多时，选购重点从吸力转到擦拭方式和水量。', '不是所有木地板都能湿拖，先确认地板养护要求。'],
  '分区清洁': ['按区域安排清洁，例如把餐厅和卧室分开考虑。', '分区不代表能自动判断每种地板的养护要求。'],
  '紧凑机身': ['在卧室、公寓等面积有限的空间里，摆放时更容易规划。', '请同时核对机身与充电座尺寸，给进出通道留出空间。'],
  '低噪扫拖': ['在较小的居住空间里，兼顾日常清洁和降低声音干扰的需要。', '不同地面与清洁方式下的实际声音可能不同。'],
  '凸面启停键': ['按凸起的大键开始或暂停当前清扫。', '用于单房间干扫，不代表支持语音控制或自动清扫全屋。'],
  '凹面回座键': ['按凹面小键请求回座充电。', '为充电座留出通道，回座不等于自动倒灰。'],
  '半月充电座': ['为 S8 回声补充电量。', '仅充电，不集尘、不补水。'],
  '毛发干扫': ['清除硬质地面的散落毛发和浮灰。', '仍可能缠绕，不清理积水，也不湿拖。'],
  '分段胶刷': ['分段刷体让清洁后查看刷面和刷端更直接。', '胶刷不能保证不缠毛，清扫结束应先停机再查看。'],
  '可拆刷端盖': ['从机底查看胶刷端部并清理缠绕的毛发。', '只涉及用户可接触的刷件，不是拆修电机或电池。'],
  '方形点扫键': ['针对眼前的一小片干燥碎屑启动点扫。', '只在有人照看时使用，不负责定时全屋清洁。'],
  '短程局部清洁': ['餐后或进门时，清理局部松散颗粒。', '完成后由人取回，不用于液体和湿黏脏污。'],
  '无主滚刷吸口': ['用直吸口收集干燥的浮灰和碎屑。', '没有主滚刷，不淋洗吸口，不自动倾倒尘盒。'],
  '定时任务': ['可按作息安排清扫时间，启动前先收好线材和小件。', '定时启动不代表无需照看，也不会自动排除地面的障碍。'],
}
