create temp table q as 
            select x.id, x.game_id, g.tipoff_at, g.status, h.abbreviation home_ab, a.abbreviation away_ab, x.player_id, pl.name,
                   t.abbreviation team_ab, x.market, x.side, x.line, x.prob, x.prob_push, x.model_prob, x.market_prob,
                   x.min_odds, x.book, x.odds, x.ev, x.books, x.created_at,
                   pg.did_not_play, pg.points, pg.rebounds, pg.assists
            from (select p.*, row_number() over (partition by p.game_id, p.player_id, p.market
                                                 order by p.created_at desc, p.id desc) rn
                  from nba.picks p join nba.games gg on gg.game_id = p.game_id
                  where p.created_at < gg.tipoff_at and gg.tipoff_at > now() - interval '4 hours' and gg.tipoff_at <= now() + interval '36 hours') x
            join nba.games g on g.game_id = x.game_id
            join nba.teams h on h.team_id = g.home_team_id join nba.teams a on a.team_id = g.away_team_id
            join nba.players pl on pl.player_id = x.player_id
            left join nba.player_games pg on pg.game_id = x.game_id and pg.player_id = x.player_id
            left join nba.teams t on t.team_id = pg.team_id
            where x.rn = 1
             and not exists (select 1 from nba.player_availability a
                             where a.game_id = x.game_id and a.player_id = x.player_id
                               and a.reported_at > x.created_at
                               and (a.status = 'out' or coalesce(a.play_probability, 1) < 0.5)
                               and a.reported_at = (select max(b.reported_at) from nba.player_availability b
                                                    where b.game_id = x.game_id and b.player_id = x.player_id));
select count(*) rows from q;
select count(*) filter (where prob = 'NaN' or prob_push = 'NaN' or model_prob = 'NaN' or market_prob = 'NaN' or min_odds = 'NaN' or odds = 'NaN' or ev = 'NaN') nan,
 count(*) filter (where min_odds in ('Infinity','-Infinity') or odds in ('Infinity','-Infinity') or ev in ('Infinity','-Infinity') or market_prob in ('Infinity','-Infinity')) inf,
 count(*) filter (where prob_push is null) push_null, count(*) filter (where market_prob is null) mp_null,
 count(*) filter (where model_prob is null) mo_null, count(*) filter (where books is null) books_null,
 count(*) filter (where name is null) name_null from q;
select status, count(*) from q group by 1;
select market, side, line, prob, prob_push, model_prob, market_prob, min_odds, book, odds, ev, books from q where not (prob_push between 0 and 1) or not (market_prob between 0 and 1) or not (model_prob between 0 and 1) or ev is null or odds is null limit 10;
