// Convert the supplied inspection report into attributed dataset descriptions.
const fs = require('node:fs');
const {JSDOM} = require('jsdom');
const TurndownService = require('turndown');
const {gfm} = require('turndown-plugin-gfm');
const reportURL = 'http://10.26.15.53:18800/polymer-databases-report.html';
const doc = new JSDOM(fs.readFileSync('seed/source/polymer-databases-report.html','utf8')).window.document;
const inventory = JSON.parse(fs.readFileSync('seed/source/inventory.json','utf8'));
const td = new TurndownService({headingStyle:'atx',codeBlockStyle:'fenced'});td.use(gfm);
td.addRule('section-title',{filter:node=>node.nodeType===1&&node.classList.contains('section-title'),replacement:content=>'\n\n### '+content+'\n\n'});
td.addRule('metadata-row',{filter:node=>node.nodeType===1&&node.classList.contains('meta-row'),replacement:(content,node)=>'\n\n**'+node.querySelector('.meta-label').textContent.trim()+'**：'+td.turndown(node.querySelector('.meta-value').innerHTML)+'\n\n'});
td.addRule('property-tags',{filter:node=>node.nodeType===1&&node.classList.contains('tag-row'),replacement:(content,node)=>'\n\n**属性标签**：'+Array.from(node.querySelectorAll('.tag')).map(x=>x.textContent.trim()).join(' · ')+'\n\n'});
td.addRule('source-notes',{filter:node=>node.nodeType===1&&(node.classList.contains('note')||node.classList.contains('warn')),replacement:content=>'\n\n> '+content.trim().replaceAll('\n','\n> ')+'\n\n'});
const descriptions = [
 ['分子动力学','高通量全原子分子动力学计算，记录聚合物密度、热学、力学、电学与输运性质。','密度','热导率','分子动力学'],
 ['结构生成','接近百万条聚合物结构字符串，包含合成可及性评分，适用于结构生成和模型训练。','结构生成','SMILES','合成可及性'],
 ['结构生成','基于单体库和聚合反应规则构建的虚拟聚合物集合，提供单体与生成结构的对应关系。','结构生成','单体','聚合反应'],
 ['机器学习','热固性聚合物与环氧单体库，配套热学、力学、气体渗透性质预测模型。','性质预测','热学','气体渗透'],
 ['结构生成','开放大分子基因组：单体库、组合聚合物空间以及图神经网络生成模型。','结构生成','单体','图神经网络'],
 ['量子化学','开放大分子基因组的物性计算归档，包含电子性质、三维描述符与溶剂相互作用参数。','电子性质','量子化学','溶解性'],
 ['机器学习','面向聚合物语言模型的大规模结构与预测物性数据，覆盖热学、力学、电学和气体输运。','性质预测','SMILES','Parquet'],
 ['结构与拓扑','聚合物链的拓扑图、邻接矩阵与回转半径数据，用于分析拓扑和链尺寸的关系。','拓扑','回转半径','图描述符'],
 ['实验数据','聚合物–溶剂和小分子溶解性实验记录，配套溶解性预测模型。','溶解性','实验','溶剂'],
 ['分子动力学','扩展的多类别聚合物物性数据库，包含分子动力学、量子化学、溶解参数和原始快照。','分子动力学','介电','溶解性'],
 ['实验数据','聚合物溶解性与浊点温度资源。本地归档主要为说明文件，完整实验数据尚未收录。','溶解性','浊点','实验'],
 ['实验数据','聚合物相行为数据库，整理 Flory–Huggins 相互作用参数和玻璃化转变温度。','相行为','玻璃化温度','溶解性'],
 ['机器学习','用于聚合物识别与性质预测的实验表、分子描述符目录和图神经网络代码。','图神经网络','玻璃化温度','性质预测'],
 ['文献数据','从聚合物科学文献提取物性信息的在线资源。本地保留资源说明，不包含完整批量数据。','文献','信息提取','性质预测'],
 ['实验数据','开环聚合反应热力学数据，包含单体、反应焓、熵、自由能与上限温度。','热力学','开环聚合','实验'],
 ['实验数据','聚合物纳米复合材料数据库归档，包含材料组成、制备过程、电学、流变和微观结构记录。','纳米复合','流变','介电'],
 ['文献数据','从已发表研究整理的聚合物分子动力学模拟元信息，记录力场、温度、密度和来源论文。','文献','分子动力学','力场'],
 ['分子动力学','高通量聚合物电解质模拟资源。本地只有入口与说明，原始大规模轨迹需源站授权获取。','电解质','离子电导','分子动力学'],
 ['量子化学','用于机器学习原子间势的聚合物构型数据，包含原子位置、能量、力、应力与电子性质。','量子化学','原子间势','Parquet'],
 ['实验数据','融合文献实验数据、量子化学计算与机器学习预测的多物性聚合物数据库。','多物性','实验','量子化学'],
];
const result=[];
for(let i=1;i<=20;i++){
 const n=String(i).padStart(2,'0');const card=doc.querySelector('#ds'+n);const inv=inventory.find(x=>x.directory.startsWith(n+'_'));
 const [category,description,...tags]=descriptions[i-1];
 const name=card.querySelector('h2').textContent.split(' — ')[0].trim();
 const subtitle=card.querySelector('h2').textContent.replace(name,'').replace(/^ — /,'').trim();
 const body=card.querySelector('.card-body');
 const src=[...card.querySelectorAll('.meta-row')].find(x=>x.querySelector('.meta-label')?.textContent.trim()==='Source');
 const scale=[...card.querySelectorAll('.meta-row')].find(x=>x.querySelector('.meta-label')?.textContent.trim()==='Scale')?.querySelector('.meta-value')?.textContent.trim();
 const localDoc=inv.docs.find(x=>x.path.split('/').length===2&&x.path.toLowerCase().includes('readme'));
 const unavailable=[11,14,18].includes(i);
 const status=unavailable?'metadata_only':i===6?'partial':'available';
 let overview=`## 数据集介绍\n\n${description}\n\n> 以下规模与字段说明引自 2026-07-29 的检查报告；页面顶部文件数与存储量以本次实际归档为准。来源报告中的“Complete”表示当时的归档状态，不代表源数据库的完整覆盖。\n\n`+td.turndown(body.innerHTML);
 if(localDoc) overview+='\n\n---\n\n## 归档附带说明\n\n'+localDoc.text;
 const correctionNames={4:'PolyUniverse (04):',9:'PolySol (09):',10:'PolyOmics (10):',13:'PolyID (13):',16:'NanoMine (16):',19:'OPoly26 (19):'};
 const corrections=[...doc.querySelectorAll('li')].filter(x=>correctionNames[i]&&x.textContent.trim().startsWith(correctionNames[i]));
 if(corrections.length) overview+='\n\n## 检查报告更正\n\n'+corrections.map(x=>td.turndown(x.innerHTML)).join('\n\n');
 overview+=`\n\n---\n\n## 来源与归档\n\n[查看原始检查报告](${reportURL}#ds${n})。源目录：\`hpc:/polymer-multi-modal/open-databases/${inv.directory}\`。文件保持原始格式；压缩包未自动解压。原始文件和处理后数据分别收录，避免混淆。\n`;
 result.push({slug:inv.directory.toLowerCase().replaceAll('_','-'),name,subtitle,description,overview_markdown:overview,category,tags,status,source_url:src?.querySelector('a')?.href||reportURL+'#ds'+n,license:i===20?'CC BY 4.0（据来源报告）':'以原始数据集许可为准',owner:'课题组 · 开放数据归档',version:'1',featured:[1,10,19,20].includes(i),source_path:'/polymer-multi-modal/open-databases/'+inv.directory,metadata:{directory:inv.directory,report_url:reportURL+'#ds'+n,report_date:'2026-07-29',reported_scale:scale,availability_note:unavailable?'仅元信息：完整原始数据未收录':'已归档本地现有文件；不保证覆盖源数据库全部内容',collection:'开放聚合物数据'}});
}
const extras=[
 ['21_QMe14S','QMe14S','量子化学','源目录已建立，但实际为空，尚无数据文件可下载。','metadata_only',['待补充']],
 ['22_PolyBench26','PolyBench26','机器学习','聚合物物性预测开放基准，包含来源数据、结构表示、划分索引、模型代码和已归档实验结果。','available',['基准评测','性质预测','机器学习']],
 ['Processed_data','Processed Data · 处理后数据','衍生数据','按原始数据库组织的数据处理产物，保留已有文件与目录结构。','available',['数据处理','衍生数据']],
 ['Repaired_data','Repaired Data · 修复数据','衍生数据','现有修复批次的归档。修复操作和原始来源以批次中的记录为准。','available',['数据修复','衍生数据']],
 ['Standardized_data','Standardized Data · 标准化数据','衍生数据','多阶段标准化处理结果，保留阶段目录、数据与说明文件。','available',['标准化','衍生数据']]
];
for(const [directory,name,category,description,status,tags] of extras){const inv=inventory.find(x=>x.directory===directory);const primary=inv.docs.find(x=>x.path===directory+'/README.md');result.push({slug:directory.toLowerCase().replaceAll('_','-'),name,subtitle:directory==='22_PolyBench26'?'Polymer Property Prediction Benchmark':'课题组归档',description,overview_markdown:`## 数据集介绍\n\n${description}\n\n此目录不在 2026-07-29 的 20 项检查报告中，于本次归档时发现。内容范围以实际文件为准。\n\n`+(primary?.text||'尚未提供完整的数据说明。请结合文件名、批次记录和源目录核实处理方法与用途。')+'\n\n## 来源\n\n源目录：`/polymer-multi-modal/open-databases/'+directory+'`。',category,tags,status,source_url:directory==='22_PolyBench26'?'https://arxiv.org/abs/2609.27036':'',license:'以来源许可为准',owner:'课题组 · 数据归档',version:'1',featured:false,source_path:'/polymer-multi-modal/open-databases/'+directory,metadata:{directory,collection:category==='衍生数据'?'课题组处理产物':'开放聚合物数据',availability_note:status==='metadata_only'?'空目录，未收录数据文件':'现有目录文件归档'}});}
result.push({slug:'archive-documentation',name:'Archive Documentation · 总体说明',subtitle:'数据源清单与归档说明',description:'本批开放数据库的总体说明、数据源清单和已有数据库结构方案。',overview_markdown:fs.readFileSync('seed/source/archive-README.md','utf8'),category:'文献数据',tags:['数据说明','来源清单'],status:'available',source_url:reportURL,license:'以来源许可为准',owner:'课题组 · 数据归档',version:'1',featured:false,source_path:'/polymer-multi-modal/open-databases',metadata:{directory:'.',collection:'归档说明'}});
fs.writeFileSync('seed/catalog.json',JSON.stringify(result,null,2)+'\n');console.log('Generated',result.length,'catalog entries');
