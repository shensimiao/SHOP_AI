/* 演示数据：首次打开时写入 localStorage，之后可在「数据管理」里重置 */
window.SEED = {
  version: 1,
  shops: [
    {
      id: "shop-1", name: "神思喵袜铺", platform: "pdd", status: "正常",
      sales30d: 186420, orders30d: 3120, pendingShip: 46, afterSale: 5,
      rating: 4.82, target30d: 220000, expireAt: "2027-03-12",
      note: "主店，丝袜/打底裤为主，日单量稳定。", createdAt: "2024-08-16"
    },
    {
      id: "shop-2", name: "喵屋情趣旗舰店", platform: "pdd", status: "正常",
      sales30d: 128600, orders30d: 1840, pendingShip: 22, afterSale: 3,
      rating: 4.75, target30d: 150000, expireAt: "2027-01-20",
      note: "情趣内衣类目，客单价高，注意尺码咨询。", createdAt: "2024-11-02"
    },
    {
      id: "shop-3", name: "神思喵袜铺·抖店", platform: "douyin", status: "正常",
      sales30d: 96480, orders30d: 1420, pendingShip: 18, afterSale: 2,
      rating: 4.9, target30d: 120000, expireAt: "2026-12-28",
      note: "直播间引流款为主，12 月底需续保证金。", createdAt: "2025-03-21"
    },
    {
      id: "shop-4", name: "甜心丝袜馆", platform: "taobao", status: "限流",
      sales30d: 54320, orders30d: 760, pendingShip: 31, afterSale: 8,
      rating: 4.61, target30d: 90000, expireAt: "2027-05-09",
      note: "搜索流量下滑，售后率偏高，需优化详情页。", createdAt: "2023-06-08"
    },
    {
      id: "shop-5", name: "夜猫子成人用品", platform: "douyin", status: "正常",
      sales30d: 41200, orders30d: 520, pendingShip: 9, afterSale: 1,
      rating: 4.7, target30d: 60000, expireAt: "2026-12-05",
      note: "新店爬坡中，12/5 类目资质到期。", createdAt: "2026-05-19"
    },
    {
      id: "shop-6", name: "ShopPulse 跨境店", platform: "shopee", status: "待授权",
      sales30d: 0, orders30d: 0, pendingShip: 0, afterSale: 0,
      rating: null, target30d: 30000, expireAt: "",
      note: "虾皮开店资料准备中，平台策略待定。", createdAt: "2026-11-10"
    }
  ],
  products: [
    {
      id: "p-1", title: "日系薄款连裤袜 20D 防勾丝 10 双装", emoji: "🧦",
      category: "丝袜", source: { type: "1688", offerId: "728419305612", supplier: "诸暨市柔丝袜业" },
      cost: 6.8, price: 19.9, stock: 860, status: "active", shopIds: ["shop-1", "shop-3"],
      updatedAt: "2026-11-19T09:20:00"
    },
    {
      id: "p-2", title: "光腿神器加绒打底裤 冬季裸感保暖", emoji: "🩱",
      category: "打底裤", source: { type: "1688", offerId: "745180293377", supplier: "义乌暖绒服饰" },
      cost: 12.5, price: 39.9, stock: 420, status: "active", shopIds: ["shop-1", "shop-4"],
      updatedAt: "2026-11-18T16:42:00"
    },
    {
      id: "p-3", title: "法式蕾丝情趣内衣套装 三件套", emoji: "🎀",
      category: "情趣内衣", source: { type: "1688", offerId: "701238445590", supplier: "汕头魅影内衣" },
      cost: 22.0, price: 69.0, stock: 168, status: "active", shopIds: ["shop-2", "shop-5"],
      updatedAt: "2026-11-19T11:05:00"
    },
    {
      id: "p-4", title: "纯欲风吊带睡裙 冰丝缎面 情侣款", emoji: "👗",
      category: "家居服", source: { type: "1688", offerId: "769203114428", supplier: "苏州丝语服饰" },
      cost: 18.6, price: 59.0, stock: 96, status: "active", shopIds: ["shop-2"],
      updatedAt: "2026-11-17T14:30:00"
    },
    {
      id: "p-5", title: "JK 制服风过膝袜 长筒袜 学院风", emoji: "🧦",
      category: "丝袜", source: { type: "1688", offerId: "713990284451", supplier: "诸暨市柔丝袜业" },
      cost: 4.2, price: 12.9, stock: 1240, status: "active", shopIds: ["shop-1", "shop-4"],
      updatedAt: "2026-11-16T10:12:00"
    },
    {
      id: "p-6", title: "猫耳 cos 发箍 仿真毛绒兽耳", emoji: "🐱",
      category: "cos 配饰", source: { type: "1688", offerId: "735602118874", supplier: "义乌萌趣饰品" },
      cost: 5.6, price: 18.8, stock: 0, status: "offline", shopIds: ["shop-4"],
      updatedAt: "2026-11-15T19:26:00"
    },
    {
      id: "p-7", title: "开裆提臀三角连裤袜 情趣丝袜", emoji: "🪢",
      category: "情趣内衣", source: { type: "1688", offerId: "722845610093", supplier: "汕头魅影内衣" },
      cost: 8.9, price: 29.9, stock: 310, status: "review", shopIds: ["shop-2"],
      updatedAt: "2026-11-19T08:40:00"
    },
    {
      id: "p-8", title: "秋冬加厚羊绒打底裤 高腰收腹", emoji: "🩱",
      category: "打底裤", source: { type: "1688", offerId: "758012394665", supplier: "义乌暖绒服饰" },
      cost: 16.8, price: 49.9, stock: 205, status: "pending", shopIds: [],
      updatedAt: "2026-11-19T13:15:00"
    },
    {
      id: "p-9", title: "复古格纹百褶裙 高腰显瘦", emoji: "👗",
      category: "裙装", source: { type: "local", note: "本地档口实拍图 / 商品资料.xlsx 第 12 行" },
      cost: 28.0, price: 89.0, stock: 64, status: "active", shopIds: ["shop-4"],
      updatedAt: "2026-11-14T17:08:00"
    },
    {
      id: "p-10", title: "无痕冰丝内裤 女士中腰 5 条装", emoji: "🩲",
      category: "内衣", source: { type: "1688", offerId: "740028815573", supplier: "汕头内衣工厂店" },
      cost: 9.5, price: 29.9, stock: 540, status: "active", shopIds: ["shop-1", "shop-3"],
      updatedAt: "2026-11-18T09:55:00"
    },
    {
      id: "p-11", title: "性感镂空网纱睡袍 家居外搭", emoji: "👘",
      category: "家居服", source: { type: "1688", offerId: "781125690034", supplier: "苏州丝语服饰" },
      cost: 24.0, price: 79.0, stock: 38, status: "active", shopIds: ["shop-2", "shop-5"],
      updatedAt: "2026-11-19T10:30:00"
    },
    {
      id: "p-12", title: "防滑硅胶隐形肩带 内衣配件 3 对", emoji: "🪝",
      category: "内衣配件", source: { type: "local", note: "本地小商品市场，已拍白底图" },
      cost: 1.8, price: 9.9, stock: 2100, status: "pending", shopIds: [],
      updatedAt: "2026-11-19T14:02:00"
    },
    {
      id: "p-13", title: "狐仙尾巴 cos 道具 可拆卸", emoji: "🦊",
      category: "cos 配饰", source: { type: "1688", offerId: "726683410295", supplier: "义乌萌趣饰品" },
      cost: 13.2, price: 45.0, stock: 12, status: "active", shopIds: ["shop-3", "shop-4"],
      updatedAt: "2026-11-16T21:44:00"
    },
    {
      id: "p-14", title: "圣诞限定红白条纹过膝袜", emoji: "🎄",
      category: "丝袜", source: { type: "1688", offerId: "790344128806", supplier: "诸暨市柔丝袜业" },
      cost: 5.1, price: 16.9, stock: 680, status: "pending", shopIds: ["shop-1"],
      updatedAt: "2026-11-19T15:18:00"
    }
  ],
  trend: [
    { label: "11/13", value: 12800 },
    { label: "11/14", value: 14200 },
    { label: "11/15", value: 15600 },
    { label: "11/16", value: 16800 },
    { label: "11/17", value: 17200 },
    { label: "11/18", value: 18900 },
    { label: "11/19", value: 21400 }
  ],
  activities: [
    { type: "product", text: "「圣诞限定红白条纹过膝袜」已加入铺货队列", time: "2026-11-19T15:18:00" },
    { type: "shop", text: "夜猫子成人用品 类目资质将于 12/05 到期", time: "2026-11-19T12:10:00" },
    { type: "product", text: "「开裆提臀三角连裤袜」提交平台审核", time: "2026-11-19T08:40:00" },
    { type: "order", text: "神思喵袜铺 新增 46 笔待发货订单", time: "2026-11-19T08:05:00" },
    { type: "shop", text: "甜心丝袜馆 近 7 天搜索流量下降 18%", time: "2026-11-18T20:32:00" },
    { type: "product", text: "「猫耳 cos 发箍」库存售罄，已自动下架", time: "2026-11-15T19:26:00" }
  ]
};
