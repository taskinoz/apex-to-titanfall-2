// Sky visibility plus diffuse bounce for an existing port's read-only triangle scene.
// Writes two RGB terms per texel of every 4x4 receiver chart, then per probe:
// response to a unit sky, and response to a unit sun. Colours are applied later.
#define main PortSunBakeMain
#include "bake_phase_lighting.cpp"
#undef main
#include <limits>

struct RayHit { uint32_t face=UINT32_MAX; float distance=0; };
struct Terms { V sky,sun; };
static_assert(sizeof(Terms)==24);
RayHit nearest(V p,V d,uint32_t ignore,float far=4096.f) {
 RayHit result;result.distance=far;
 uint32_t stack[128],used=1;stack[0]=0;
 while(used){const Node &n=nodes[stack[--used]];if(!box(n,p,d,result.distance))continue;
  if(!n.count){if(used+2>128)throw std::runtime_error("BVH traversal stack exceeded");stack[used++]=n.a;stack[used++]=n.b;continue;}
  for(uint32_t i=n.start;i<n.start+n.count;i++){
   uint32_t t=order[i];if(t==ignore)continue;const T &q=tri[t];
   V e1=q.p[1]-q.p[0],e2=q.p[2]-q.p[0],h=cross(d,e2);float det=dot(e1,h);if(std::abs(det)<1e-8f)continue;
   float inv=1/det;V s=p-q.p[0];float u=inv*dot(s,h);if(u<0||u>1)continue;
   V qq=cross(s,e1);float v=inv*dot(d,qq);if(v<0||u+v>1)continue;
   float distance=inv*dot(e2,qq);if(distance>.1f&&distance<result.distance)result={t,distance};
  }
 }
 return result;
}
V multiply(V a,V b){return {a.x*b.x,a.y*b.y,a.z*b.z};}
V sunDirection;std::vector<V> albedos;
// First-pass light on world faces; props use the fallback.
std::vector<Terms> indirect;
Terms sample(V p,V normal,uint32_t self,int samples,bool sphere){
 V tangent=unit(cross(std::abs(normal.z)<.9f?V{0,0,1}:V{1,0,0},normal));
 V bitangent=cross(normal,tangent);Terms sum={{0,0,0},{0,0,0}};
 for(int k=0;k<samples;k++){
  float z=sphere?1-2*(k+.5f)/samples:std::sqrt((k+.5f)/samples),r=std::sqrt(std::max(0.f,1-z*z)),angle=k*2.39996323f;
  V d=tangent*(r*std::cos(angle))+bitangent*(r*std::sin(angle))+normal*z;
  auto found=nearest(p,d,self);
  // The enclosing backdrop is painted sky, so anything beyond the ray range
  // and above the horizon counts as open sky.
  if(found.face==UINT32_MAX){if(d.z>.02f)sum.sky=sum.sky+V{1,1,1};continue;}
  const T &q=tri[found.face];V n=unit(cross(q.p[1]-q.p[0],q.p[2]-q.p[0]));
  if(dot(n,d)>0)n=n*(-1); // Visible side of a two-sided occluder.
  V a=albedos[found.face];Terms e={{.3f,.3f,.3f},{.06f,.06f,.06f}};
  if(found.face<indirect.size())e=indirect[found.face];
  float cosine=std::max(0.f,dot(n,sunDirection));
  if(cosine>.001f&&!hit(p+d*found.distance+n*1.5f,sunDirection,found.face))e.sun=e.sun+V{cosine,cosine,cosine};
  // Cosine-weighted hemisphere sampling cancels the Lambertian pi factors.
  sum.sky=sum.sky+multiply(a,e.sky);sum.sun=sum.sun+multiply(a,e.sun);
 }
 return {sum.sky*(1.f/samples),sum.sun*(1.f/samples)};
}
template<class F>void parallel(size_t count,const char*name,F work){
 std::atomic<size_t>next{0};std::vector<std::thread>threads;
 for(unsigned th=0;th<std::max(1u,std::min(14u,std::thread::hardware_concurrency()));th++)threads.emplace_back([&]{
  while(true){size_t start=next.fetch_add(256);if(start>=count)break;
   for(size_t i=start;i<std::min(count,start+256);i++)work(i);
   if(start%131072==0)std::cout<<name<<" "<<start<<" / "<<count<<"\n"<<std::flush;}
 });
 for(auto &t:threads)t.join();
}
int main(int argc,char**argv){try{
 if(argc!=11){std::cerr<<"triangles jobs casters albedos probes output sun-x sun-y sun-z samples\n";return 2;}
 tri=load<T>(argv[1]);auto jobs=load<Job>(argv[2]);auto casters=load<uint8_t>(argv[3]);albedos=load<V>(argv[4]);auto probes=load<V>(argv[5]);
 if(tri.size()!=casters.size()||tri.size()!=albedos.size()||jobs.size()>tri.size())throw std::runtime_error("input counts differ");
 sunDirection=unit({std::stof(argv[7]),std::stof(argv[8]),std::stof(argv[9])});int samples=std::stoi(argv[10]);
 if(samples<1||samples>256)throw std::runtime_error("invalid quality");
 for(uint32_t i=0;i<tri.size();i++)if(casters[i])order.push_back(i);
 if(order.empty())throw std::runtime_error("empty casters");nodes.reserve(order.size()/2);build(0,order.size());
 std::cout<<"Bounce BVH: "<<order.size()<<" casters; "<<jobs.size()<<" receiver charts; "<<probes.size()<<" probes\n"<<std::flush;
 std::vector<Terms> first(jobs.size()),output(jobs.size()*16+probes.size());
 parallel(jobs.size(),"first pass",[&](size_t i){
  const Job &j=jobs[i];V n=unit(j.n[0]+j.n[1]+j.n[2]);V p=(j.p[0]+j.p[1]+j.p[2])*(1.f/3);
  first[i]=sample(p+n*1.5f,n,uint32_t(i),16,false);});
 indirect=std::move(first);
 parallel(jobs.size(),"texels",[&](size_t i){
  const Job &j=jobs[i];
  float den=(j.uv[1].y-j.uv[2].y)*(j.uv[0].x-j.uv[2].x)+(j.uv[2].x-j.uv[1].x)*(j.uv[0].y-j.uv[2].y);
  if(std::abs(den)<1e-12f)return;
  float tx=std::floor(std::min({j.uv[0].x,j.uv[1].x,j.uv[2].x})/4)*4,ty=std::floor(std::min({j.uv[0].y,j.uv[1].y,j.uv[2].y})/4)*4;
  V flat=unit(cross(j.p[1]-j.p[0],j.p[2]-j.p[0]));
  if(dot(flat,j.n[0]+j.n[1]+j.n[2])<0)flat=flat*(-1);
  for(int y=0;y<4;y++)for(int x=0;x<4;x++){
   float xx=tx+x+.5f,yy=ty+y+.5f;
   float a=((j.uv[1].y-j.uv[2].y)*(xx-j.uv[2].x)+(j.uv[2].x-j.uv[1].x)*(yy-j.uv[2].y))/den;
   float b=((j.uv[2].y-j.uv[0].y)*(xx-j.uv[2].x)+(j.uv[0].x-j.uv[2].x)*(yy-j.uv[2].y))/den,c=1-a-b;
   // Gutter texels take the nearest barycentric position, kept slightly inside.
   a=std::max(a,.02f);b=std::max(b,.02f);c=std::max(c,.02f);float s=1/(a+b+c);a*=s;b*=s;c*=s;
   V p=j.p[0]*a+j.p[1]*b+j.p[2]*c,n=unit(j.n[0]*a+j.n[1]*b+j.n[2]*c);
   output[i*16+y*4+x]=sample(p+flat*1.5f,n,uint32_t(i),samples,false);
  }});
 parallel(probes.size(),"probes",[&](size_t i){output[jobs.size()*16+i]=sample(probes[i],{0,0,1},UINT32_MAX,samples*8,true);});
 std::ofstream f(argv[6],std::ios::binary);f.write((char*)output.data(),output.size()*sizeof(Terms));if(!f)throw std::runtime_error("output write failed");
 return 0;
 }catch(const std::exception&e){std::cerr<<e.what()<<"\n";return 1;}}
