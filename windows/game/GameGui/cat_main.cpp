#include "commander_cat_assessment.hpp"
#include "commander_cat_embryo.hpp"
#include "commander_cat_fleets.hpp"
#include "commander_cat_database.hpp"
#include "commander_cat_inventory.hpp"
#include "commander_cat_settings.hpp"

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <shellapi.h>
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

#include <algorithm>
#include <csignal>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <random>
#include <set>
#include <sstream>

#ifndef AZUR_LANE_COMMANDER_CAT_DATA_DIR
#error "GUI target needs AZUR_LANE_COMMANDER_CAT_DATA_DIR"
#endif
#ifndef GAME_USER_DATA_DIR
#error "GUI target needs GAME_USER_DATA_DIR"
#endif
#ifndef GAME_GUI_WEB_DIR
#error "GUI target needs GAME_GUI_WEB_DIR"
#endif
#ifndef GAME_DATA_DIR
#error "GUI target needs GAME_DATA_DIR"
#endif
#ifndef AZUR_LANE_WIKI_REFRESH_SCRIPT
#error "GUI target needs AZUR_LANE_WIKI_REFRESH_SCRIPT"
#endif
#ifndef AZUR_LANE_WIKI_REFRESH_PREVIEW
#error "GUI target needs AZUR_LANE_WIKI_REFRESH_PREVIEW"
#endif
#ifndef AZUR_LANE_PYTHON_EXECUTABLE
#error "GUI target needs AZUR_LANE_PYTHON_EXECUTABLE"
#endif
#ifndef GAME_GUI_DEFAULT_ROUTE
#define GAME_GUI_DEFAULT_ROUTE "home"
#endif

namespace {

std::string escapeJson(const std::string& value) {
    std::ostringstream out;
    for (unsigned char c : value) {
        switch (c) {
            case '"': out << "\\\""; break;
            case '\\': out << "\\\\"; break;
            case '\n': out << "\\n"; break;
            case '\r': out << "\\r"; break;
            case '\t': out << "\\t"; break;
            default:
                if (c < 0x20)
                    out << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                        << static_cast<int>(c);
                else out << c;
        }
    }
    return out.str();
}

std::string json(const std::string& value) { return "\"" + escapeJson(value) + "\""; }

std::string readFile(const std::filesystem::path& path, bool binary = false) {
    std::ifstream input(path, binary ? std::ios::binary : std::ios::in);
    if (!input) return {};
    return {std::istreambuf_iterator<char>(input), {}};
}

std::string urlDecode(const std::string& value) {
    std::string result;
    for (std::size_t i = 0; i < value.size(); ++i) {
        if (value[i] == '+') result.push_back(' ');
        else if (value[i] == '%' && i + 2 < value.size()) {
            result.push_back(static_cast<char>(std::stoi(value.substr(i + 1, 2), nullptr, 16)));
            i += 2;
        } else result.push_back(value[i]);
    }
    return result;
}

std::map<std::string, std::string> form(const std::string& body) {
    std::map<std::string, std::string> result;
    std::size_t start = 0;
    while (start <= body.size()) {
        const auto end = body.find('&', start);
        const auto part = body.substr(start, end - start);
        const auto equal = part.find('=');
        result[urlDecode(part.substr(0, equal))] = equal == std::string::npos
            ? "" : urlDecode(part.substr(equal + 1));
        if (end == std::string::npos) break;
        start = end + 1;
    }
    return result;
}

std::vector<std::string> split(const std::string& value, char delimiter) {
    std::vector<std::string> result;
    std::stringstream stream(value);
    std::string item;
    while (std::getline(stream, item, delimiter)) if (!item.empty()) result.push_back(item);
    return result;
}

std::string names(const CommanderCatDatabase& database,
                  const std::vector<std::string>& ids) {
    std::string result;
    for (const auto& id : ids) {
        if (!result.empty()) result += " + ";
        result += database.requireTalent(id).name;
    }
    return result.empty() ? "无" : result;
}

std::string upgradeNames(const CommanderCatDatabase& database,
                         const std::vector<TalentUpgradeAction>& actions) {
    std::string result;
    for (const auto& action : actions) {
        if (!result.empty()) result += "；";
        for (std::size_t i = 0; i < action.pathTalentIds.size(); ++i) {
            if (i) result += " → ";
            result += database.requireTalent(action.pathTalentIds[i]).name;
        }
        if (action.requiredPoints > 0)
            result += "（" + std::to_string(action.requiredPoints) + "点）";
    }
    return result.empty() ? "无" : result;
}

std::string shellQuote(const std::string& value) {
#ifdef _WIN32
    std::string result = "\"";
    for (char c : value) {
        if (c == '"') result += "\\\"";
        else result.push_back(c);
    }
    return result + "\"";
#else
    std::string result = "'";
    for (char c : value) {
        if (c == '\'') result += "'\\''";
        else result.push_back(c);
    }
    return result + "'";
#endif
}

#ifdef _WIN32
using SocketHandle = SOCKET;
constexpr SocketHandle InvalidSocket = INVALID_SOCKET;
void closeSocket(SocketHandle socket) { closesocket(socket); }
#else
using SocketHandle = int;
constexpr SocketHandle InvalidSocket = -1;
void closeSocket(SocketHandle socket) { close(socket); }
#endif

struct Request {
    std::string method, path, body;
    std::map<std::string, std::string> headers;
};

Request parseRequest(SocketHandle client) {
    std::string raw;
    char buffer[8192];
    std::size_t headerEnd = std::string::npos, contentLength = 0;
    while (true) {
        const auto count = recv(client, buffer, sizeof(buffer), 0);
        if (count <= 0) break;
        raw.append(buffer, static_cast<std::size_t>(count));
        if (headerEnd == std::string::npos &&
            (headerEnd = raw.find("\r\n\r\n")) != std::string::npos) {
            const auto marker = raw.find("Content-Length:");
            if (marker != std::string::npos)
                contentLength = static_cast<std::size_t>(std::stoul(raw.substr(marker + 15)));
        }
        if (headerEnd != std::string::npos && raw.size() >= headerEnd + 4 + contentLength) break;
    }
    Request request;
    const auto first = raw.find("\r\n");
    std::istringstream line(raw.substr(0, first));
    line >> request.method >> request.path;
    std::size_t position = first + 2;
    while (position < headerEnd) {
        const auto end = raw.find("\r\n", position);
        const auto text = raw.substr(position, end - position);
        const auto colon = text.find(':');
        if (colon != std::string::npos) {
            auto key = text.substr(0, colon), value = text.substr(colon + 1);
            while (!value.empty() && value.front() == ' ') value.erase(value.begin());
            request.headers[key] = value;
        }
        position = end + 2;
    }
    if (headerEnd != std::string::npos)
        request.body = raw.substr(headerEnd + 4, contentLength);
    return request;
}

void respond(SocketHandle client, int status, const std::string& type, const std::string& body) {
    const std::string reason = status == 200 ? "OK" : status == 400 ? "Bad Request" :
        status == 403 ? "Forbidden" : status == 404 ? "Not Found" : "Internal Server Error";
    std::ostringstream header;
    header << "HTTP/1.1 " << status << ' ' << reason << "\r\nContent-Type: " << type
           << "\r\nContent-Length: " << body.size()
           << "\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n";
    const auto value = header.str();
    send(client, value.data(), static_cast<int>(value.size()), 0);
    send(client, body.data(), static_cast<int>(body.size()), 0);
}

void writeFile(const std::filesystem::path& path,const std::string& content) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path,std::ios::binary);out<<content;
    if(!out)throw std::runtime_error("Cannot write local service file");
}
std::filesystem::path cacheDirectory() {
    if(const char* value=std::getenv("GAME_CACHE_DIR"))return value;
    return std::filesystem::path(GAME_DATA_DIR).parent_path()/"cache";
}

std::filesystem::path userDataDirectory() {
    const char* value = std::getenv("GAME_GUI_USER_DATA_DIR");
    if (!value || !*value) value = std::getenv("AZUR_LANE_GUI_USER_DATA_DIR");
    return std::filesystem::path(value && *value ? value : GAME_USER_DATA_DIR);
}

void ensureDirectories() {
    std::filesystem::create_directories(userDataDirectory() / "azur_lane");
}

class GuiApp {
public:
    GuiApp()
        : database_(CommanderCatDatabase::loadFromDirectory(AZUR_LANE_COMMANDER_CAT_DATA_DIR)),
          inventory_(userDataDirectory() / "azur_lane/commander_cat_inventory.csv"),
          settings_(userDataDirectory() / "azur_lane/commander_cat_settings.csv"),
          assessor_(database_), pairer_(database_, assessor_), planner_(pairer_),
          graduation_(database_) {
        ensureDirectories();
        inventory_.load();
        settings_.load();
        std::random_device random;
        std::ostringstream token;
        for (int i = 0; i < 4; ++i) token << std::hex << random();
        token_ = token.str();
    }

    void run() {
#ifdef _WIN32
        WSADATA wsa{};
        if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
            throw std::runtime_error("cannot initialize Winsock");
#else
        std::signal(SIGPIPE, SIG_IGN);
#endif
        SocketHandle server = socket(AF_INET, SOCK_STREAM, 0);
        if (server == InvalidSocket) throw std::runtime_error("cannot create socket");
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        address.sin_port = 0;
        if (bind(server, reinterpret_cast<sockaddr*>(&address), sizeof(address)) < 0)
            throw std::runtime_error("cannot bind local server");
        if (listen(server, 16) < 0) throw std::runtime_error("cannot listen");
#ifdef _WIN32
        int length = sizeof(address);
#else
        socklen_t length = sizeof(address);
#endif
        getsockname(server, reinterpret_cast<sockaddr*>(&address), &length);
        const std::string baseUrl = "http://127.0.0.1:" + std::to_string(ntohs(address.sin_port));
        const std::string url = baseUrl + "/#/" + GAME_GUI_DEFAULT_ROUTE;
        std::cout << "游戏助手 GUI 已启动：" << url << "\n按 Ctrl+C 停止。\n" << std::flush;
        if (std::getenv("GAME_GUI_NO_BROWSER") == nullptr &&
            std::getenv("AZUR_LANE_GUI_NO_BROWSER") == nullptr)
#ifdef _WIN32
            ShellExecuteA(nullptr, "open", url.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
#else
            std::system(("open '" + url + "' >/dev/null 2>&1").c_str());
#endif
        while (true) {
            const SocketHandle client = accept(server, nullptr, nullptr);
            if (client == InvalidSocket) continue;
            try { handle(client); }
            catch (const std::exception& error) {
                respond(client, 500, "application/json; charset=utf-8",
                        "{\"error\":" + json(error.what()) + "}");
            }
            closeSocket(client);
        }
    }

private:
    std::pair<int,std::string> fleetCommand(const std::string& action, const std::string& input="{}") const {
        if(input.size()>1024*1024)throw std::runtime_error("编队数据过大");
        const auto directory=cacheDirectory()/("fleet-session-"+token_);
        std::filesystem::create_directories(directory);
        writeFile(directory/"request.json",input);
        const bool sync=action.rfind("sync-",0)==0;
        const auto script=std::filesystem::path(AZUR_LANE_WIKI_REFRESH_SCRIPT).parent_path()/(sync?"windows_sync.py":"fleet_plans.py");
        const auto operation=sync?action.substr(5):action;
        const std::string command=shellQuote(AZUR_LANE_PYTHON_EXECUTABLE)+" -X utf8 "+shellQuote(script.string())+
            " "+operation+" --catalog "+shellQuote((std::filesystem::path(GAME_DATA_DIR)/"azur_lane/fleet_ships").string())+
            " --user-file "+shellQuote((userDataDirectory()/"azur_lane/fleet_plans.json").string())+
            " --input "+shellQuote((directory/"request.json").string())+
            " --team-output "+shellQuote((directory/"teams.tsv").string())+
            " --computed-result "+shellQuote((directory/"computed.json").string())+
            " >"+shellQuote((directory/"result.json").string())+" 2>&1";
        #ifdef _WIN32
        const int status=std::system(("\""+command+"\"").c_str());
#else
        const int status=std::system(command.c_str());
#endif
        auto result=readFile(directory/"result.json");
        if(result.empty())result="{\"error\":\"编队服务没有返回数据\"}";
        return {status,result};
    }

    std::string fleetMemberJson(const FleetCatChoice& member) const {
        const auto embryo=assessEmbryo(database_,member.cat);
        const auto& species=database_.requireSpecies(member.cat.catId);
        std::ostringstream out;
        out<<"{\"id\":"<<json(member.cat.instanceId)<<",\"catId\":"<<json(member.cat.catId)
           <<",\"name\":"<<json(species.name)<<",\"nickname\":"<<json(member.cat.nickname)
           <<",\"grade\":"<<json(embryo.tier)<<",\"talentValue\":"<<member.talentValue
           <<",\"skillValue\":"<<member.skillValue<<",\"target\":"<<json(names(database_,member.route.targetTalentIds))
           <<",\"retained\":"<<json(names(database_,member.route.retainedTalentIds))
           <<",\"acquire\":"<<json(names(database_,member.route.acquireTalentIds))
           <<",\"upgrades\":"<<json(upgradeNames(database_,member.route.upgradeActions))
           <<",\"replacement\":"<<json(names(database_,member.route.replacementTalentIds))
           <<",\"flexible\":"<<json(names(database_,member.route.flexibleInitialTalentIds))
           <<",\"trainingPlan\":"<<trainingPlanJson(member.route)
           <<",\"points\":"<<member.route.requiredPoints<<",\"reasons\":[";
        for(std::size_t i=0;i<member.reasons.size();++i){if(i)out<<',';out<<json(member.reasons[i]);}
        out<<"],\"targetTalentIds\":[";
        for(std::size_t i=0;i<member.route.targetTalentIds.size();++i){if(i)out<<',';out<<json(member.route.targetTalentIds[i]);}
        out<<"]}";return out.str();
    }

    std::string realFleetRecommendations(bool theoretical=false) const {
        std::istringstream input(readFile(cacheDirectory()/("fleet-session-"+token_)/"teams.tsv"));
        std::vector<FleetTeam> teams;std::string line;
        while(std::getline(input,line)){
            const auto fields=split(line,'\t');
            if(fields.size()!=6&&fields.size()!=7&&fields.size()!=8)throw std::runtime_error("编队输入格式错误");
            if(fields[0]=="TEAM"){teams.push_back({fields[1],fields[2],fields[3],fields[4],fields[5],{}});teams.back().priority=fields.size()>=7?std::stoi(fields[6]):1;teams.back().planId=fields.size()==8?fields[7]:"";}
            else if(fields[0]=="SHIP"&&!teams.empty())teams.back().ships.push_back({fields[1],fields[2],fields[3],fields[4],std::stoi(fields[5])});
            else throw std::runtime_error("未知编队记录");
        }
        std::vector<InventoryCat> hypothetical;
        if(theoretical)for(const auto& species:database_.species()){
            InventoryCat cat;cat.catId=species.catId;cat.instanceId="theory_"+species.catId;
            hypothetical.push_back(cat);
        }
        const auto recommendations=recommendRealFleets(database_,assessor_,theoretical?hypothetical:inventory_.cats(),teams,theoretical);
        std::ostringstream out;out<<"{\"ok\":true,\"teams\":[";
        for(std::size_t i=0;i<recommendations.size();++i){
            if(i)out<<',';const auto& r=recommendations[i];
            out<<"{\"id\":"<<json(r.team.id)<<",\"planId\":"<<json(r.team.planId)<<",\"name\":"<<json(r.team.name)<<",\"warning\":"<<json(r.warning)
               <<",\"complete\":"<<(r.complete?"true":"false");
            if(r.complete)out<<",\"commander\":"<<fleetMemberJson(r.commander)<<",\"staff\":"<<fleetMemberJson(r.staff);
            out<<'}';
        }
        out<<"]}";return out.str();
    }

    std::string embryoUsesJson(const InventoryCat& cat) const {
        const auto assessment = assessEmbryo(database_, cat);
        std::ostringstream out;
        out << '[';
        bool first = true;
        for (const auto& use : assessment.uses) {
            if (!first) out << ',';
            first = false;
            out << "{\"name\":" << json(use.name) << ",\"tier\":" << json(use.tier)
                << ",\"specialValue\":" << use.specialValue
                << ",\"normalPoints\":" << use.normalPoints << ",\"contributions\":[";
            bool firstTalent = true;
            for (const auto& contribution : use.contributions) {
                if (!firstTalent) out << ',';
                firstTalent = false;
                out << "{\"name\":" << json(database_.requireTalent(contribution.talentId).name)
                    << ",\"specialValue\":" << contribution.specialValue
                    << ",\"normalPoints\":" << contribution.normalPoints << '}';
            }
            out << "]}";
        }
        out << ']';
        return out.str();
    }


    std::vector<std::string> validateInitialTalents(
            const CommanderCatSpecies& species,
            const std::vector<std::string>& requested,
            bool allowOutsidePool) const {
        if (species.fixedRoute) {
            const auto route = database_.fixedRouteFor(species.catId);
            if (route.empty()) throw std::runtime_error("固定成长猫缺少初始路线数据");
            return route.front()->talentIds;
        }
        if (requested.empty()) throw std::runtime_error("请选择游戏中实际出现的初始天赋");
        std::set<std::string> families;
        int level1 = 0, level2 = 0;
        std::vector<std::string> outside;
        const auto& pool = database_.initialPoolFor(species.catId);
        for (const auto& id : requested) {
            const auto& talent = database_.requireTalent(id);
            if (talent.kind != TalentKind::Normal && talent.kind != TalentKind::Special)
                throw std::runtime_error("库存只能录入普通或特殊初始天赋");
            if (talent.kind == TalentKind::Special && talent.level != 1)
                throw std::runtime_error("特殊天赋固定为1级");
            if (talent.kind == TalentKind::Normal && (talent.level < 1 || talent.level > 2))
                throw std::runtime_error("普通初始天赋只能是1级或2级");
            if (!families.insert(talent.familyId).second)
                throw std::runtime_error("同一成长链不能重复选择");
            if (talent.kind == TalentKind::Normal && talent.level == 2) ++level2;
            else ++level1;
            if (!pool.count(id)) outside.push_back(talent.name);
        }
        bool valid = false;
        if (species.rarity == "SSR")
            valid = (level1 == 3 && level2 == 0) || (level1 == 2 && level2 == 1) ||
                    (level1 == 0 && level2 == 2);
        else if (species.rarity == "SR")
            valid = (level1 == 2 && level2 == 0) || (level1 == 0 && level2 == 1);
        else if (species.rarity == "R") valid = level1 == 1 && level2 == 0;
        if (!valid) throw std::runtime_error(species.rarity + " 初始等级结构不合法");
        if (!outside.empty() && !allowOutsidePool) {
            std::string message = "CONFIRM_POOL:以下天赋不在当前已观测初始池：";
            for (std::size_t i = 0; i < outside.size(); ++i) {
                if (i) message += " + ";
                message += outside[i];
            }
            message += "。初始池记录可能不完整，确认这是游戏中的实际结果后仍可保存。";
            throw std::runtime_error(message);
        }
        return requested;
    }

    std::string suggested(const PotentialAssessment& result,
                          const std::string& excludedInstance = {}) const {
        return assessor_.uniqueNickname(result, inventory_.cats(), excludedInstance);
    }

    PotentialAssessment potentialFor(const std::string& catId,
                                     const std::vector<std::string>& talents,
                                     const std::string& instanceId = {}) const {
        InventoryCat preview{instanceId.empty() ? "PREVIEW" : instanceId,
                             catId, "", talents, std::nullopt, {}};
        return assessor_.assessPotential(preview);
    }

    std::string assessmentPreview(const std::map<std::string, std::string>& values) const {
        const auto& species = database_.requireSpecies(values.at("cat_id"));
        const auto rawTalents = split(values.count("talents") ? values.at("talents") : "", ',');
        bool poolConfirmation = false;
        std::string poolWarning;
        std::vector<std::string> talents;
        try {
            talents = validateInitialTalents(species, rawTalents, false);
        } catch (const std::exception& error) {
            const std::string message = error.what();
            if (message.rfind("CONFIRM_POOL:", 0) != 0) throw;
            poolConfirmation = true;
            poolWarning = message.substr(std::string("CONFIRM_POOL:").size());
            talents = validateInitialTalents(species, rawTalents, true);
        }
        const std::string id = values.count("id") ? values.at("id") : "";
        const auto result = potentialFor(species.catId, talents, id);
        std::ostringstream out;
        out << "{\"valid\":true,\"nickname\":" << json(suggested(result, id))
            << ",\"poolConfirmation\":" << (poolConfirmation ? "true" : "false")
            << ",\"poolWarning\":" << json(poolWarning)
            << ",\"fixed\":" << (result.fixedGrowth ? "true" : "false")
            << ",\"feasibility\":" << result.score
            << ",\"feasibilityTier\":" << json(result.fixedGrowth ? "固定" : result.tier)
            << ",\"embryoExplanation\":" << json(result.embryoExplanation)
            << ",\"ceiling\":" << (result.ceilingQuantified ? std::to_string(result.ceilingScore) : "null")
            << ",\"ceilingTier\":" << json(result.ceilingQuantified ? result.ceilingTier : "U")
            << ",\"route\":" << json(result.hasRoute
                ? result.finalRoute.category + " / " + toText(result.finalRoute.slot) +
                  " / " + result.finalRoute.buildStyle : "暂无可用路线")
            << ",\"target\":" << json(result.hasRoute
                ? names(database_, result.finalRoute.targetTalentIds) : "无")
            << ",\"retained\":" << json(result.hasRoute
                ? names(database_, result.finalRoute.retainedTalentIds) : "无")
            << ",\"acquire\":" << json(result.hasRoute
                ? names(database_, result.finalRoute.acquireTalentIds) : "无")
            << ",\"upgrades\":" << json(result.hasRoute
                ? upgradeNames(database_, result.finalRoute.upgradeActions) : "无")
            << ",\"replacement\":" << json(result.hasRoute
                ? names(database_, result.finalRoute.replacementTalentIds) : "无")
            << ",\"points\":" << (result.hasRoute ? result.finalRoute.requiredPoints : 0)
            << ",\"routesDiffer\":" << (result.routesDiffer ? "true" : "false")
            << ",\"practicalRoute\":" << json(result.hasRoute
                ? result.practicalRoute.category + " / " + toText(result.practicalRoute.slot) +
                  " / " + result.practicalRoute.buildStyle : "暂无可用路线")
            << ",\"practicalFeasibility\":" << result.practicalRoute.feasibilityScore
            << ",\"practicalTier\":" << json(result.practicalRoute.feasibilityTier)
            << ",\"practicalTarget\":" << json(result.hasRoute
                ? names(database_, result.practicalRoute.targetTalentIds) : "无")
            << ",\"practicalPriority\":" << json(result.hasRoute
                ? names(database_, result.practicalRoute.priorityTalentIds) : "无")
            << ",\"practicalRetained\":" << json(result.hasRoute
                ? names(database_, result.practicalRoute.retainedTalentIds) : "无")
            << ",\"practicalAcquire\":" << json(result.hasRoute
                ? names(database_, result.practicalRoute.acquireTalentIds) : "无")
            << ",\"practicalUpgrades\":" << json(result.hasRoute
                ? upgradeNames(database_, result.practicalRoute.upgradeActions) : "无")
            << ",\"practicalReplacement\":" << json(result.hasRoute
                ? names(database_, result.practicalRoute.replacementTalentIds) : "无")
            << ",\"practicalPoints\":" << (result.hasRoute ? result.practicalRoute.requiredPoints : 0)
            << ",\"trainingPlan\":" << trainingPlanJson(result.finalRoute)
            << ",\"practicalTrainingPlan\":" << trainingPlanJson(result.practicalRoute)
            << ",\"selected\":" << json(names(database_, talents)) << '}';
        return out.str();
    }

    std::string trainingPlanJson(const RouteAssessment& r) const {
        auto array=[](const std::vector<std::string>& ids) {
            std::string value="["; for(const auto& id:ids) {if(value.size()>1)value+=",";value+=json(id);} return value+"]";
        };
        std::ostringstream out;
        out << "{\"targetTalentIds\":" << array(r.targetTalentIds)
            << ",\"retainedTalentIds\":" << array(r.retainedTalentIds)
            << ",\"acquireTalentIds\":" << array(r.acquireTalentIds)
            << ",\"replacementTalentIds\":" << array(r.replacementTalentIds)
            << ",\"flexibleInitialTalentIds\":" << array(r.flexibleInitialTalentIds)
            << ",\"priorityTalentIds\":" << array(r.priorityTalentIds)
            << ",\"requiredPoints\":" << r.requiredPoints
            << ",\"reachable\":" << (r.reachable?"true":"false")
            << ",\"unreachableReason\":" << json(r.reachable ? "" : "目标路线无法在五槽、六点及学习限制内完成")
            << ",\"fixedGrowth\":" << (r.buildId.rfind("fixed",0)==0?"true":"false")
            << ",\"upgradeActions\":[";
        bool first=true;
        for(const auto& action:r.upgradeActions) {
            if(!first)out<<','; first=false;
            out << "{\"familyId\":" << json(action.pathTalentIds.empty()?"":database_.requireTalent(action.pathTalentIds.front()).familyId)
                << ",\"pathTalentIds\":" << array(action.pathTalentIds)
                << ",\"requiredPoints\":" << action.requiredPoints << '}';
        }
        out << "]}"; return out.str();
    }

    std::string pairMemberJson(const InventoryCat& cat, const RouteAssessment& route,
                               double fit, const std::string& label,
                               const std::string& slot) const {
        const auto& species = database_.requireSpecies(cat.catId);
        std::ostringstream out;
        out << "{\"id\":" << json(cat.instanceId) << ",\"catId\":" << json(cat.catId)
            << ",\"name\":" << json(species.name) << ",\"nickname\":" << json(cat.nickname)
            << ",\"slot\":" << json(slot) << ",\"style\":" << json(route.buildStyle)
            << ",\"fit\":" << fit << ",\"fitLabel\":" << json(label)
            << ",\"target\":" << json(names(database_, route.targetTalentIds))
            << ",\"priority\":" << json(names(database_, route.priorityTalentIds))
            << ",\"trainingPlan\":" << trainingPlanJson(route) << '}';
        return out.str();
    }

    std::string snapshot() const {
        std::ostringstream out;
        out << "{\"token\":" << json(token_) << ",\"species\":[";
        bool first = true;
        for (const auto& cat : database_.species()) {
            if (!first) out << ',';
            first = false;
            const auto fixedRoute = database_.fixedRouteFor(cat.catId);
            const auto fixedInitial = fixedRoute.empty() ? std::vector<std::string>{}
                                                         : fixedRoute.front()->talentIds;
            out << "{\"id\":" << json(cat.catId) << ",\"name\":" << json(cat.name)
                << ",\"faction\":" << json(cat.faction) << ",\"rarity\":" << json(cat.rarity)
                << ",\"fixed\":" << (cat.fixedRoute ? "true" : "false")
                << ",\"fixedInitial\":" << json(names(database_, fixedInitial))
                << ",\"pool\":[";
            bool poolFirst = true;
            for (const auto& talentId : database_.initialPoolFor(cat.catId)) {
                if (!poolFirst) out << ',';
                poolFirst = false;
                out << json(talentId);
            }
            out << "]}";
        }
        out << "],\"talents\":[";
        first = true;
        for (const auto& talent : database_.talents()) {
            if (talent.kind == TalentKind::Fixed || talent.kind == TalentKind::Placeholder ||
                (talent.kind == TalentKind::Normal && talent.level > 2)) continue;
            if (!first) out << ',';
            first = false;
            out << "{\"id\":" << json(talent.talentId)
                << ",\"family\":" << json(talent.familyId)
                << ",\"name\":" << json(talent.name)
                << ",\"kind\":" << json(toText(talent.kind))
                << ",\"level\":" << talent.level << '}';
        }
        out << "],\"trainingTalents\":[";
        first=true;
        for(const auto& talent:database_.talents()) {
            if(talent.kind==TalentKind::Placeholder)continue;
            if(!first)out<<',';first=false;
            out<<"{\"id\":"<<json(talent.talentId)<<",\"name\":"<<json(talent.name)
               <<",\"family\":"<<json(talent.familyId)<<",\"level\":"<<talent.level<<'}';
        }
        out << "],\"inventory\":[";
        std::set<std::string> batchUsed;
        std::map<std::string, std::string> batchNames;
        // A scan may reorder CSV rows. Reserve valid existing numbers before
        // assigning new ones; sorting IDs makes collision repair deterministic.
        std::vector<const InventoryCat*> namingOrder;
        for (const auto& cat : inventory_.cats()) namingOrder.push_back(&cat);
        std::sort(namingOrder.begin(), namingOrder.end(), [](const auto* a, const auto* b) {
            return a->instanceId < b->instanceId;
        });
        std::map<std::string, std::string> nicknameBases;
        for (const auto* cat : namingOrder) {
            const auto base = assessor_.nicknameBase(assessor_.assessPotential(*cat));
            nicknameBases[cat->instanceId] = base;
            auto existing = cat->nickname;
            const std::string completed = "成";
            if (existing.size() >= completed.size() &&
                existing.compare(existing.size()-completed.size(), completed.size(), completed)==0)
                existing.resize(existing.size()-completed.size());
            if (existing.rfind(base, 0) != 0) continue;
            const auto suffix = existing.substr(base.size());
            const bool numbered = !suffix.empty() && suffix.front() != '0' &&
                std::all_of(suffix.begin(), suffix.end(), [](unsigned char ch) { return ch >= '0' && ch <= '9'; });
            if (numbered && database_.nicknameAllowed(existing) && batchUsed.insert(existing).second)
                batchNames[cat->instanceId] = existing;
        }
        for (const auto* cat : namingOrder) {
            if (batchNames.count(cat->instanceId)) continue;
            const auto& base = nicknameBases.at(cat->instanceId);
            for (std::size_t serial = 1;; ++serial) {
                const auto candidate = base + std::to_string(serial);
                if (database_.nicknameAllowed(candidate) && batchUsed.insert(candidate).second) {
                    batchNames[cat->instanceId] = candidate;
                    break;
                }
            }
        }
        first = true;
        for (const auto& cat : inventory_.cats()) {
            const auto& species = database_.requireSpecies(cat.catId);
            const auto result = assessor_.assessPotential(cat);
            if (!first) out << ',';
            first = false;
            out << "{\"id\":" << json(cat.instanceId) << ",\"catId\":" << json(cat.catId)
                << ",\"name\":" << json(species.name) << ",\"rarity\":" << json(species.rarity)
                << ",\"faction\":" << json(species.faction) << ",\"nickname\":" << json(cat.nickname)
                << ",\"batchNickname\":" << json(batchNames.at(cat.instanceId))
                << ",\"image\":" << json("/assets/commander_cats/" + cat.catId + ".png")
                << ",\"initial\":" << json(names(database_, cat.initialTalentIds))
                << ",\"initialIds\":[";
            for (std::size_t i = 0; i < cat.initialTalentIds.size(); ++i) {
                if (i) out << ',';
                out << json(cat.initialTalentIds[i]);
            }
            out << "],\"fixed\":" << (result.fixedGrowth ? "true" : "false")
                << ",\"feasibility\":" << result.score
                << ",\"feasibilityTier\":" << json(result.fixedGrowth ? "固定" : result.tier)
                << ",\"embryoExplanation\":" << json(result.embryoExplanation)
                << ",\"embryoUses\":" << embryoUsesJson(cat)
                << ",\"protectedRare\":" << (result.protectedRare ? "true" : "false")
                << ",\"trainingPlan\":" << trainingPlanJson(result.finalRoute)
                << ",\"practicalTrainingPlan\":" << trainingPlanJson(result.practicalRoute)
                << ",\"ruleVersion\":" << json(CAT_EMBRYO_RULE_VERSION)
                << ",\"ceiling\":" << (result.ceilingQuantified ? std::to_string(result.ceilingScore) : "null")
                << ",\"ceilingTier\":" << json(result.ceilingQuantified ? result.ceilingTier : "U")
                << ",\"near\":" << (result.nearGraduationStart ? "true" : "false");
            if (result.hasRoute) {
                out << ",\"category\":" << json(result.finalRoute.category)
                    << ",\"slot\":" << json(toText(result.finalRoute.slot))
                    << ",\"style\":" << json(result.finalRoute.buildStyle)
                    << ",\"target\":" << json(names(database_, result.finalRoute.targetTalentIds))
                    << ",\"priority\":" << json(names(database_, result.finalRoute.priorityTalentIds))
                    << ",\"retained\":" << json(names(database_, result.finalRoute.retainedTalentIds))
                    << ",\"acquire\":" << json(names(database_, result.finalRoute.acquireTalentIds))
                    << ",\"upgrades\":" << json(upgradeNames(database_, result.finalRoute.upgradeActions))
                    << ",\"replacement\":" << json(names(database_, result.finalRoute.replacementTalentIds))
                    << ",\"flexible\":" << json(names(database_, result.finalRoute.flexibleInitialTalentIds))
                    << ",\"junk\":" << json(names(database_, result.finalRoute.unrelatedInitialTalentIds))
                    << ",\"points\":" << result.finalRoute.requiredPoints
                    << ",\"finalRoute\":" << json(result.finalRoute.category + " / " +
                        toText(result.finalRoute.slot) + " / " + result.finalRoute.buildStyle)
                    << ",\"routesDiffer\":" << (result.routesDiffer ? "true" : "false")
                    << ",\"guide\":" << json(result.finalRoute.guideRecommendation)
                    << ",\"practicalRoute\":" << json(result.practicalRoute.category + " / " +
                        toText(result.practicalRoute.slot) + " / " + result.practicalRoute.buildStyle)
                    << ",\"practicalFeasibility\":" << result.practicalRoute.feasibilityScore
                    << ",\"practicalTier\":" << json(result.practicalRoute.feasibilityTier)
                    << ",\"practicalTarget\":" << json(names(database_, result.practicalRoute.targetTalentIds))
                    << ",\"practicalPriority\":" << json(names(database_, result.practicalRoute.priorityTalentIds))
                    << ",\"practicalRetained\":" << json(names(database_, result.practicalRoute.retainedTalentIds))
                    << ",\"practicalAcquire\":" << json(names(database_, result.practicalRoute.acquireTalentIds))
                    << ",\"practicalUpgrades\":" << json(upgradeNames(database_, result.practicalRoute.upgradeActions))
                    << ",\"practicalReplacement\":" << json(names(database_, result.practicalRoute.replacementTalentIds))
                    << ",\"practicalFlexible\":" << json(names(database_, result.practicalRoute.flexibleInitialTalentIds))
                    << ",\"practicalPoints\":" << result.practicalRoute.requiredPoints
                    << ",\"practicalGuide\":" << json(result.practicalRoute.guideRecommendation);
            }
            out << '}';
        }

        out << "]"
            << ",\"stats\":{\"species\":" << database_.species().size()
            << ",\"builds\":" << database_.builds().size()
            << ",\"rankings\":" << database_.rankings().size()
            << ",\"guides\":" << database_.guideRecommendations().size() << "}"
            << ",\"guideCount\":" << database_.guideRecommendations().size() << '}';
        return out.str();
    }

    std::string appSnapshot() const {
        return "{\"token\":" + json(token_) +
            ",\"automationToken\":" + json(readFile(AZUR_CAT_AUTOMATION_TOKEN_FILE)) +
            ",\"commanderCats\":" + std::to_string(inventory_.cats().size()) + "}";
    }

    bool authorized(const Request& request) const {
        const auto found = request.headers.find("X-Azur-Token");
        return found != request.headers.end() && found->second == token_;
    }

    std::pair<int, std::string> wikiRefresh(const std::string& flag) const {
        const auto directory=cacheDirectory()/("wiki-session-"+token_);
        std::filesystem::create_directories(directory);
        const auto resultPath=directory/"result.json";
        const auto logPath=directory/"update.log";
        std::filesystem::remove(resultPath);
        const std::string command = shellQuote(AZUR_LANE_PYTHON_EXECUTABLE) + " -X utf8 " +
            shellQuote(AZUR_LANE_WIKI_REFRESH_SCRIPT) + " " + flag +
            " --result "+shellQuote(resultPath.string())+" >"+shellQuote(logPath.string())+" 2>&1";
#ifdef _WIN32
        const int status = std::system(("\""+command+"\"").c_str());
#else
        const int status = std::system(command.c_str());
#endif
        auto result = readFile(resultPath);
        if (result.empty() || status!=0) {
            if(result.empty())result="{\"ok\":false,\"error\":"+json("WIKI更新程序未生成本次结果，退出码 "+std::to_string(status)+"；日志："+logPath.string()+"；"+readFile(logPath).substr(0,2000))+"}";
        }
        return {status, result};
    }

    void mutation(const Request& request) {
        if (!authorized(request)) throw std::runtime_error("invalid local session token");
        inventory_.load();
        const auto values = form(request.body);
        std::string path = request.path;
        if (path.rfind("/api/commander-cats/", 0) == 0)
            path = "/api/" + path.substr(std::string("/api/commander-cats/").size());
        if (path == "/api/delete") {
            inventory_.remove(values.at("id"));
        } else if (path == "/api/add" || path == "/api/update") {
            const auto& species = database_.requireSpecies(values.at("cat_id"));
            const auto rawTalents = split(values.count("talents") ? values.at("talents") : "", ',');
            const bool allowOutside = values.count("allow_outside") && values.at("allow_outside") == "1";
            auto talents = validateInitialTalents(species, rawTalents, allowOutside);
            const std::string id = path == "/api/update" ? values.at("id") : "";
            const auto nickname = suggested(potentialFor(species.catId, talents, id), id);
            if (path == "/api/add")
                inventory_.add(species.catId, nickname, std::move(talents));
            else inventory_.update(id, species.catId, nickname, std::move(talents));
        } else if (path == "/api/settings") {
            std::map<std::string, int> counts;
            for (const auto& category : CommanderCatSettings::categories()) {
                const auto found = values.find(category);
                if (found == values.end()) throw std::runtime_error("缺少舰队数量：" + category);
                try {
                    std::size_t used = 0;
                    counts[category] = std::stoi(found->second, &used);
                    if (used != found->second.size()) throw std::invalid_argument("trailing");
                } catch (...) { throw std::runtime_error(category + "舰队数量必须是 0—3"); }
            }
            settings_.setFleetCounts(counts);
        } else throw std::runtime_error("unknown mutation");
    }

    void handle(SocketHandle client) {
        const auto request = parseRequest(client);
        if(request.method=="POST" && request.path.rfind("/api/local-sync/",0)==0) {
            if(!authorized(request))return respond(client,403,"application/json","{\"error\":\"invalid local session token\"}");
            const auto action=request.path.substr(16);
            const std::set<std::string> allowed={"inventory-export","import-preview","import-apply","catalog-start","catalog-status","catalog-apply"};
            if(!allowed.count(action))throw std::runtime_error("Unknown sync action");
            const auto values=form(request.body);
            const auto result=fleetCommand("sync-"+action,values.count("payload")?values.at("payload"):"{}");
            return respond(client,result.first==0?200:400,"application/json; charset=utf-8",result.second);
        }

        if(request.path=="/api/commander-cats/fleets"&&request.method=="GET"){
            const auto result=fleetCommand("snapshot");
            return respond(client,result.first==0?200:400,"application/json; charset=utf-8",result.second);
        }
        if(request.method=="POST"&&(request.path=="/api/commander-cats/fleets/save"||request.path=="/api/commander-cats/fleets/recommend"||request.path=="/api/commander-cats/fleets/theory"||request.path=="/api/commander-cats/fleets/export")){
            if(!authorized(request))return respond(client,403,"application/json; charset=utf-8","{\"error\":\"invalid local session token\"}");
            try {
                const auto values=form(request.body);
                const bool save=request.path=="/api/commander-cats/fleets/save";
                const bool exporting=request.path=="/api/commander-cats/fleets/export";
                const bool theory=request.path=="/api/commander-cats/fleets/theory";
                auto result=fleetCommand(save?"save":exporting?"export":theory?"theory":"recommend",values.at("payload"));
                if(!save&&!exporting&&result.first==0){
                    inventory_.load();
                    auto calculated=realFleetRecommendations(theory);
                    if(theory)return respond(client,200,"application/json; charset=utf-8",calculated);
                    writeFile(cacheDirectory()/("fleet-session-"+token_)/"computed.json",calculated);
                    result=fleetCommand("store-result",values.at("payload"));
                }
                return respond(client,result.first==0?200:400,"application/json; charset=utf-8",result.second);
            }catch(const std::exception& error){return respond(client,400,"application/json; charset=utf-8","{\"error\":"+json(error.what())+"}");}
        }

        if (request.method == "GET" && request.path == "/api/app/snapshot")
            return respond(client, 200, "application/json; charset=utf-8", appSnapshot());
        if (request.method == "GET" &&
            (request.path == "/api/snapshot" || request.path == "/api/commander-cats/snapshot")) {
            inventory_.load();
            return respond(client, 200, "application/json; charset=utf-8", snapshot());
        }
        if (request.method == "POST" &&
            (request.path == "/api/preview" || request.path == "/api/commander-cats/preview")) {
            if (!authorized(request))
                return respond(client, 403, "application/json; charset=utf-8",
                               "{\"error\":\"invalid local session token\"}");
            try {
                return respond(client, 200, "application/json; charset=utf-8",
                               assessmentPreview(form(request.body)));
            } catch (const std::exception& error) {
                return respond(client, 400, "application/json; charset=utf-8",
                               "{\"error\":" + json(error.what()) + "}");
            }
        }
        if (request.method == "POST" &&
            (request.path == "/api/wiki-preview" || request.path == "/api/wiki-apply")) {
            if (!authorized(request))
                return respond(client, 403, "application/json; charset=utf-8",
                               "{\"error\":\"invalid local session token\"}");
            const auto result = wikiRefresh(request.path == "/api/wiki-preview" ? "--prepare" : "--apply");
            return respond(client, result.first == 0 ? 200 : 400,
                           "application/json; charset=utf-8", result.second);
        }
        const bool catMutation = request.path == "/api/delete" || request.path == "/api/add" ||
            request.path == "/api/update" ||
            request.path == "/api/settings" ||
            request.path.rfind("/api/commander-cats/", 0) == 0;
        if (request.method == "POST" && catMutation) {
            try {
                mutation(request);
                respond(client, 200, "application/json; charset=utf-8", "{\"ok\":true}");
            } catch (const std::exception& error) {
                respond(client, 400, "application/json; charset=utf-8",
                        "{\"error\":" + json(error.what()) + "}");
            }
            return;
        }

        const std::filesystem::path base = GAME_GUI_WEB_DIR;
        std::filesystem::path file;
        if (request.path == "/") file = base / "index.html";
        else if (request.path == "/style.css") file = base / "style.css";
        else if (request.path == "/training_plan.js") file = base / "training_plan.js";
        else if (request.path == "/fleet_plans.js") file = base / "fleet_plans.js";
        else if (request.path == "/sync.js") file = base / "sync.js";
        else if (request.path == "/tasks.js") file = base / "tasks.js";
        else if (request.path.find("..") == std::string::npos && request.path.rfind("/assets/fleet-ships/",0)==0)
            file=std::filesystem::path(GAME_DATA_DIR)/"azur_lane/fleet_ships/portraits"/request.path.substr(20);
        else if (request.path == "/app.js") file = base / "app.js";
        else if (request.path.find("..") == std::string::npos &&
                 request.path.rfind("/assets/commander_cats/", 0) == 0)
            file = std::filesystem::path(GAME_DATA_DIR) /
                   "azur_lane/assets/commander_cats" /
                   request.path.substr(std::string("/assets/commander_cats/").size());
        else return respond(client, 404, "text/plain", "not found");
        if (!std::filesystem::exists(file) && request.path.rfind("/assets/", 0) == 0)
            file = std::filesystem::path(GAME_DATA_DIR) /
                   "azur_lane/assets/commander_cats/placeholder.svg";
        const auto content = readFile(file, true);
        if (content.empty()) return respond(client, 404, "text/plain", "not found");
        const auto extension = file.extension().string();
        const std::string type = extension == ".html" ? "text/html; charset=utf-8" :
            extension == ".js" ? "application/javascript; charset=utf-8" :
            extension == ".css" ? "text/css; charset=utf-8" :
            extension == ".png" ? "image/png" :
            (extension == ".jpg" || extension == ".jpeg") ? "image/jpeg" : "image/svg+xml";
        respond(client, 200, type, content);
    }

    CommanderCatDatabase database_;
    CommanderCatInventory inventory_;
    CommanderCatSettings settings_;
    CatAssessor assessor_;
    CatPairRecommender pairer_;
    CatFleetPlanner planner_;
    CatGraduationRecommender graduation_;
    std::string token_;
};

}  // namespace

int main() {
    try { GuiApp app; app.run(); return 0; }
    catch (const std::exception& error) {
        std::cerr << "无法启动游戏助手 GUI：" << error.what() << '\n';
        return 1;
    }
}
